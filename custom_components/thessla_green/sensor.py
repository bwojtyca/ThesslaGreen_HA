from __future__ import annotations
import logging
import time
from collections import deque
from statistics import fmean
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfPower, UnitOfTemperature, UnitOfTime, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import DOMAIN
from .modbus_controller import ThesslaGreenModbusController
from .coordinator import ThesslaGreenCoordinator

_LOGGER = logging.getLogger(__name__)

SENSORS = [
    # Temperatura
    {"name": "Rekuperator Temperatura Czerpnia", "address": 16, "input_type": "input", "scale": 0.1, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer", "device_class": SensorDeviceClass.TEMPERATURE, "state_class": SensorStateClass.MEASUREMENT},
    {"name": "Rekuperator Temperatura Nawiew", "address": 17, "input_type": "input", "scale": 0.1, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer", "device_class": SensorDeviceClass.TEMPERATURE, "state_class": SensorStateClass.MEASUREMENT},
    {"name": "Rekuperator Temperatura Wywiew", "address": 18, "input_type": "input", "scale": 0.1, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer", "device_class": SensorDeviceClass.TEMPERATURE, "state_class": SensorStateClass.MEASUREMENT},
    {"name": "Rekuperator Temperatura za FPX", "address": 19, "input_type": "input", "scale": 0.1, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer", "device_class": SensorDeviceClass.TEMPERATURE, "state_class": SensorStateClass.MEASUREMENT},
    {"name": "Rekuperator Temperatura otoczenia", "address": 22, "input_type": "input", "scale": 0.1, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer", "device_class": SensorDeviceClass.TEMPERATURE, "state_class": SensorStateClass.MEASUREMENT},
    # Przepływy
    {"name": "Rekuperator Strumień nawiew", "address": 256, "input_type": "holding", "scale": 1, "precision": 1, "unit": "m3/h", "icon": "mdi:fan"},
    {"name": "Rekuperator Strumień wywiew", "address": 257, "input_type": "holding", "scale": 1, "precision": 1, "unit": "m3/h", "icon": "mdi:fan"},
    # Statusy i flagi
    {"name": "Rekuperator tryb pracy", "address": 4208, "input_type": "holding", "icon": "mdi:cog"},
    # (usunięto sensor "speedmanual" @4210 — redundantny z number "Rekuperator Prędkość" na tym samym rejestrze)

    # === Rozszerzone rejestry (fork) — potwierdzone sondą na urządzeniu ===
    # Efektywne wysterowanie wentylatorów (PWM 0..4095 -> %), działa w każdym trybie
    {"name": "Rekuperator Wydajność nawiew", "address": 1280, "input_type": "holding", "scale": 0.02442, "precision": 0, "unit": "%", "icon": "mdi:fan"},
    {"name": "Rekuperator Wydajność wywiew", "address": 1281, "input_type": "holding", "scale": 0.02442, "precision": 0, "unit": "%", "icon": "mdi:fan"},
    # 1282/1283 drive an optional DUCT heater/cooler on the supply side, not the FPX
    # pre-heater (its power is the computed "Moc FPX" below). Units without them read
    # 0 forever, so they start disabled; the card hides its duct coil when they are off.
    {"name": "Rekuperator Nagrzewnica kanałowa", "address": 1282, "input_type": "holding", "scale": 0.02442, "precision": 0, "unit": "%", "icon": "mdi:radiator", "enabled_default": False},
    {"name": "Rekuperator Chłodnica kanałowa", "address": 1283, "input_type": "holding", "scale": 0.02442, "precision": 0, "unit": "%", "icon": "mdi:snowflake", "enabled_default": False},
    # Nominalny strumień (100%) — referencja do liczenia % i skalowania
    {"name": "Rekuperator Strumień nominalny nawiew", "address": 4354, "input_type": "holding", "scale": 1, "precision": 0, "unit": "m3/h", "icon": "mdi:fan-chevron-up"},
    {"name": "Rekuperator Strumień nominalny wywiew", "address": 4355, "input_type": "holding", "scale": 1, "precision": 0, "unit": "m3/h", "icon": "mdi:fan-chevron-down"},
    # Prawdziwy status bypassu (0=nieaktywny, 1/2=aktywny)
    {"name": "Rekuperator Status bypass", "address": 4330, "input_type": "holding", "icon": "mdi:valve"},
    # Kod alarmu blokującego (0 = brak)
    {"name": "Rekuperator Kod alarmu", "address": 4384, "input_type": "holding", "icon": "mdi:alert-circle-outline"},
    # Temperatury zadane (x0.5 °C)
    {"name": "Rekuperator Temperatura zadana manualny", "address": 4212, "input_type": "holding", "scale": 0.5, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer-lines"},
    {"name": "Rekuperator Temperatura komfort", "address": 8190, "input_type": "holding", "scale": 0.5, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:home-thermometer"},
    # Konfiguracja funkcji Wietrzenie
    {"name": "Rekuperator Wietrzenie intensywność", "address": 4230, "input_type": "holding", "unit": "%", "icon": "mdi:weather-windy"},
    {"name": "Rekuperator Wietrzenie czas", "address": 4233, "input_type": "holding", "unit": "min", "icon": "mdi:timer-outline"},
    # Dni do wymiany filtrów
    {"name": "Rekuperator Filtr nawiew dni", "address": 4660, "input_type": "holding", "unit": "d", "icon": "mdi:air-filter"},
    {"name": "Rekuperator Filtr wywiew dni", "address": 4662, "input_type": "holding", "unit": "d", "icon": "mdi:air-filter"},
    # Konfiguracja bypassu (read-only — zaawansowane nastawy zostają w sterowniku)
    {"name": "Rekuperator Bypass próg min", "address": 4321, "input_type": "holding", "scale": 0.5, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer-low"},
    {"name": "Rekuperator Bypass próg grzanie", "address": 4322, "input_type": "holding", "scale": 0.5, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer-plus"},
    {"name": "Rekuperator Bypass próg chłodzenie", "address": 4323, "input_type": "holding", "scale": 0.5, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer-minus"},
    {"name": "Rekuperator Bypass tryb", "address": 4331, "input_type": "holding", "icon": "mdi:tune-variant"},
    # 4332 (różnicowanie) / 4333 (intensywność) dotyczą trybu bypassu 2/3 — 800v używa
    # trybu 1 (przepustnica 100%), więc byłyby mylące ("50%"); nie wystawiamy ich.
    # Konfiguracja funkcji specjalnych (read-only)
    {"name": "Rekuperator Kominek intensywność", "address": 4228, "input_type": "holding", "unit": "%", "icon": "mdi:fireplace"},
    {"name": "Rekuperator Kominek czas", "address": 4237, "input_type": "holding", "unit": "min", "icon": "mdi:timer-outline"},
    {"name": "Rekuperator Pusty dom intensywność", "address": 4232, "input_type": "holding", "unit": "%", "icon": "mdi:home-export-outline"},
    {"name": "Rekuperator Okno intensywność", "address": 4239, "input_type": "holding", "unit": "%", "icon": "mdi:window-open-variant"},
    # Zużycie filtrów (%) — uzupełnienie do "dni do wymiany"
    {"name": "Rekuperator Filtr nawiew zużycie", "address": 4482, "input_type": "holding", "unit": "%", "icon": "mdi:air-filter"},
    {"name": "Rekuperator Filtr wywiew zużycie", "address": 4483, "input_type": "holding", "unit": "%", "icon": "mdi:air-filter"},
    # Presety intensywności biegów 1/2/3
    {"name": "Rekuperator Bieg 1 intensywność", "address": 4216, "input_type": "holding", "unit": "%", "icon": "mdi:speedometer-slow"},
    {"name": "Rekuperator Bieg 2 intensywność", "address": 4217, "input_type": "holding", "unit": "%", "icon": "mdi:speedometer-medium"},
    {"name": "Rekuperator Bieg 3 intensywność", "address": 4218, "input_type": "holding", "unit": "%", "icon": "mdi:speedometer"},
    # Zadana temperatura nawiewu w trybie CHWILOWYM (x0.5 °C)
    {"name": "Rekuperator Temperatura zadana chwilowy", "address": 4213, "input_type": "holding", "scale": 0.5, "precision": 1, "unit": UnitOfTemperature.CELSIUS, "icon": "mdi:thermometer-lines"},
    # Rzeczywista wydajność wentylacji z modułu Constant Flow (INPUT 272/273) — realna
    # intensywność w każdym trybie (dokładniejsza niż % z sygnału DAC 1280/1281).
    {"name": "Rekuperator Wydajność rzeczywista nawiew", "address": 272, "input_type": "input", "unit": "%", "icon": "mdi:fan"},
    {"name": "Rekuperator Wydajność rzeczywista wywiew", "address": 273, "input_type": "input", "unit": "%", "icon": "mdi:fan"},
    # Strumień mierzony przez CF (INPUT 274/275, m³/h)
    {"name": "Rekuperator Przepływ CF nawiew", "address": 274, "input_type": "input", "unit": "m3/h", "icon": "mdi:fan"},
    {"name": "Rekuperator Przepływ CF wywiew", "address": 275, "input_type": "input", "unit": "m3/h", "icon": "mdi:fan"},
    # Zakres nastawialnej intensywności (INPUT 276/277, %)
    {"name": "Rekuperator Intensywność min", "address": 276, "input_type": "input", "unit": "%", "icon": "mdi:speedometer-slow"},
    {"name": "Rekuperator Intensywność max", "address": 277, "input_type": "input", "unit": "%", "icon": "mdi:speedometer"},
    # Aktualny status trybu KOMFORT (4305; 0=nieaktywny/1/2)
    {"name": "Rekuperator Status komfort", "address": 4305, "input_type": "holding", "icon": "mdi:home-thermometer"},
]

def _read_device_metadata(coordinator: ThesslaGreenCoordinator) -> dict:
    """Build sw_version / serial_number for the HA device from input registers.

    Firmware: input regs 0 (major), 1 (minor), 4 (patch) -> "MM.mm.pp".
    Serial:   input regs 24-29, low byte of each -> 12 hex digits grouped in
              three quads (per the Modbus protocol doc).
    Both are constant; the coordinator's first refresh has already run before
    entities are created, so the values are available here. A missing register
    just omits its key (device page falls back to blank).
    """
    inp = coordinator.safe_data.input
    meta: dict = {}
    major, minor, patch = inp.get(0), inp.get(1), inp.get(4)
    if None not in (major, minor, patch):
        meta["sw_version"] = f"{major}.{minor}.{patch}"
    serial_regs = [inp.get(a) for a in range(24, 30)]
    if None not in serial_regs:
        hexstr = "".join(f"{r & 0xFF:02x}" for r in serial_regs)
        meta["serial_number"] = f"{hexstr[0:4]} {hexstr[4:8]} {hexstr[8:12]}"
    return meta


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    modbus_data = hass.data[DOMAIN][entry.entry_id]
    coordinator: ThesslaGreenCoordinator = modbus_data["coordinator"]
    slave = modbus_data["slave"]

    entities = [
        ModbusGenericSensor(coordinator=coordinator, slave=slave, **sensor)
        for sensor in SENSORS
    ]

    # Dodaj sensor diagnostyczny
    entities.append(ModbusUpdateIntervalSensor(coordinator=coordinator, slave=slave))

    # Metryki obliczane
    power_entity = entry.options.get("sensor_power")  # W lub kW
    if not power_entity:
        _LOGGER.warning("Nie skonfigurowano 'sensor_power' w opcjach integracji – Wskaźnik korzyści termicznej będzie 'unavailable'.")

    entities.extend([
        RekuEfficiencySensor(coordinator=coordinator, slave=slave),
        RekuRecoveryPowerSensor(coordinator=coordinator, slave=slave),
        RekuFpxPowerSensor(coordinator=coordinator, slave=slave),
        RekuFpxStageSensor(coordinator=coordinator, slave=slave),
        RekuCOPSensor(coordinator=coordinator, slave=slave, power_entity=power_entity),
        RekuScheduleSensor(coordinator=coordinator, slave=slave),
        RekuDeviceClockSensor(coordinator=coordinator, slave=slave),
        RekuClockOffsetSensor(coordinator=coordinator, slave=slave),
    ])

    async_add_entities(entities)

class ModbusGenericSensor(SensorEntity):
    """Representation of a standard Modbus sensor."""

    def __init__(self, coordinator: ThesslaGreenCoordinator, name, address, input_type="holding", scale=1.0, precision=0, unit=None, icon=None, slave=1, device_class=None, state_class=None, enabled_default=True):
        self.coordinator = coordinator
        self._attr_entity_registry_enabled_default = enabled_default
        self._address = address
        self._input_type = input_type
        self._scale = scale
        self._precision = precision
        self._unit = unit
        self._slave = slave
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_native_value = None
        self._attr_icon = icon
        self._attr_device_class = device_class
        self._attr_state_class = state_class
        self._attr_unique_id = f"thessla_sensor_{slave}_{address}"

        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"{slave}")},
            "name": "Rekuperator Thessla",
            "manufacturer": "Thessla Green",
            "model": "Modbus Rekuperator",
            # Firmware + serial from input regs 0/1/4 + 24-29 (merged into the
            # shared device by HA; only the generic sensors carry them).
            **_read_device_metadata(coordinator),
        }

    @property
    def available(self):
        return self.coordinator.last_update_success

    @property
    def native_value(self):
        if self._input_type == "input":
            raw_value = self.coordinator.safe_data.input.get(self._address)
        else:
            raw_value = self.coordinator.safe_data.holding.get(self._address)

        if raw_value is None:
            return None

        # 0x8000 (32768) is Thessla's "no reading / sensor error" sentinel for the
        # temperature inputs; without this guard a faulty/absent probe would render
        # as ~-3276.8 °C (signed -32768 × 0.1). Treat it as unavailable.
        if raw_value == 0x8000:
            return None

        # Konwersja na signed int16
        raw = raw_value
        if raw > 0x7FFF:
            raw -= 0x10000

        value = raw * self._scale
        return round(value, self._precision)

    async def async_update(self):
        # Brak potrzeby ręcznego update — coordinator steruje
        pass

    async def async_added_to_hass(self):
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))

class ModbusUpdateIntervalSensor(SensorEntity):
    """Diagnostic sensor showing time between full Modbus updates."""

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        self.coordinator = coordinator
        self._slave = slave
        self._attr_name = "Modbus Update Interval"
        self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
        self._attr_unique_id = f"thessla_update_interval_{slave}"
        self._attr_icon = "mdi:clock-time-eight"
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"{slave}")},
            "name": "Rekuperator Thessla",
            "manufacturer": "Thessla Green",
            "model": "Modbus Rekuperator",
        }

    @property
    def available(self):
        return self.coordinator.last_update_success

    @property
    def native_value(self):
        return self.coordinator.safe_data.update_interval

    async def async_update(self):
        # Niepotrzebne — wszystko przez coordinator
        pass

    async def async_added_to_hass(self):
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))

# =============================
#  Metryki: sprawność / moc / COP
# =============================

class _BaseComputedSensor(SensorEntity):
    """Baza dla sensorów liczonych z koordynatora."""
    _attr_should_poll = False

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        self.coordinator = coordinator
        self._slave = slave
        self._attr_native_value = None
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"{slave}")},
            "name": "Rekuperator Thessla",
            "manufacturer": "Thessla Green",
            "model": "Modbus Rekuperator",
        }

    @property
    def available(self):
        return self.coordinator.last_update_success and self._attr_native_value is not None

    async def async_added_to_hass(self):
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))
        self._recalc()
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self):
        self._recalc()
        self.async_write_ha_state()

    # Helpers (adresy „na sztywno” wg Twoich definicji):
    def _read_temp_czerpnia(self) -> float | None:
        return self._read_input_scaled(addr=16, scale=0.1, precision=1)

    def _read_temp_nawiew(self) -> float | None:
        return self._read_input_scaled(addr=17, scale=0.1, precision=1)

    def _read_temp_wywiew(self) -> float | None:
        return self._read_input_scaled(addr=18, scale=0.1, precision=1)

    def _read_flow_nawiew(self) -> float | None:
        return self._read_holding_scaled(addr=256, scale=1.0)

    def _read_temp_behind_fpx(self) -> float | None:
        return self._read_input_scaled(addr=19, scale=0.1, precision=1)

    def _read_input_scaled(self, addr: int, scale: float, precision: int) -> float | None:
        raw = self.coordinator.safe_data.input.get(addr)
        # 0x8000 = "no reading" sentinel of the temperature probes (see ModbusGenericSensor)
        if raw is None or raw == 0x8000:
            return None
        if raw > 0x7FFF:
            raw -= 0x10000
        return round(raw * scale, precision)

    def _read_holding_scaled(self, addr: int, scale: float) -> float | None:
        raw = self.coordinator.safe_data.holding.get(addr)
        if raw is None:
            return None
        if raw > 0x7FFF:
            raw -= 0x10000
        return float(raw) * scale

    # --- Cel termiczny + bilans korzyści (wspólne dla bilansu i wskaźnika) ---
    def _read_goal(self) -> str | None:
        """Aktualny cel termiczny wg ustawienia sezonu (holding 4209).
        Zima → 'grzanie' (chcemy cieplejszy nawiew), Lato → 'chlodzenie'
        (chcemy chłodniejszy nawiew). None, gdy rejestr niedostępny."""
        season = self.coordinator.safe_data.holding.get(4209)
        if season == 1:
            return "grzanie"
        if season == 0:
            return "chlodzenie"
        return None

    def _beneficial_power_kw(self):
        """Zwraca (moc_korzystna_kW, cel, dT_wymiennik). Moc jest ZE ZNAKIEM
        względem celu: dodatnia = wymiennik wspiera cel, ujemna = działa przeciw
        celowi (np. zamknięty bypass w chłodną letnią noc). (None, cel, None)
        przy braku danych / zerowym przepływie / nieznanym sezonie."""
        To = self._read_temp_czerpnia()   # czerpnia — powietrze zewnętrzne
        Ts = self._read_temp_nawiew()     # nawiew — powietrze do domu
        flow = self._read_flow_nawiew()   # m3/h
        goal = self._read_goal()
        if None in (To, Ts) or flow is None or flow <= 0 or goal is None:
            return None, goal, None
        dt_reku = Ts - To                 # wpływ wymiennika na nawiew
        dt_benefit = dt_reku if goal == "grzanie" else -dt_reku
        p_kw = 0.000335 * flow * dt_benefit
        return round(p_kw, 3), goal, round(dt_reku, 1)

    def _bypass_active(self) -> bool:
        """Czy bypass jest teraz fizycznie otwarty (siłownik — coil 9). Wtedy
        wymiennik jest celowo omijany, więc nie oceniamy jego 'korzyści'.
        Fallback: rejestr statusu bypassu 4330 (niezerowy = otwarty)."""
        open_now = self.coordinator.safe_data.coil.get(9)
        if open_now is not None:
            return bool(open_now)
        return bool(self.coordinator.safe_data.holding.get(4330))  # None/0 → False

    def _benefit_status(self, p_kw, goal):
        """Status słowny na podstawie mocy korzystnej i celu."""
        if p_kw is None or goal is None:
            return None, None
        if self._bypass_active():        # wymiennik omijany → nie oceniamy go
            return "neutralna", "Bypass aktywny — wymiennik omijany, nie oceniam"
        if abs(p_kw) < 0.05:             # martwa strefa ~50 W → praktycznie brak wpływu
            return "neutralna", "Neutralna — wymiennik prawie nie wpływa na cel"
        if p_kw > 0:
            cel = "grzanie" if goal == "grzanie" else "chłodzenie"
            return "korzystna", f"Korzystna — wspiera {cel}"
        kier = "chłodzi" if goal == "grzanie" else "grzeje"
        return "niekorzystna", f"Niekorzystna — wymiennik {kier} nawiew, sprawdź bypass"

    def _recalc(self):
        raise NotImplementedError


class RekuEfficiencySensor(_BaseComputedSensor):
    """Sprawność [%] = ((Tnawiew - Tczerpnia) / (Twywiew - Tczerpnia)) * 100"""
    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        super().__init__(coordinator, slave)
        self._attr_name = "Rekuperator Sprawność"
        self._attr_unique_id = f"thessla_efficiency_{slave}"
        self._attr_icon = "mdi:percent"
        self._attr_native_unit_of_measurement = "%"
        self._attr_state_class = SensorStateClass.MEASUREMENT

    def _recalc(self):
        To = self._read_temp_czerpnia()
        Te = self._read_temp_wywiew()
        Ts = self._read_temp_nawiew()
        if None in (To, Te, Ts):
            self._attr_native_value = None
            return
        denom = Te - To
        if abs(denom) < 0.5:
            self._attr_native_value = None
            return
        self._attr_native_value = round(((Ts - To) / denom) * 100.0, 1)


class RekuRecoveryPowerSensor(_BaseComputedSensor):
    """Bilans termiczny rekuperacji [kW] ≈ 0.000335 * V[m3/h] * ΔT_korzyść[°C].
    Moc odzysku ZE ZNAKIEM względem celu (grzanie/chłodzenie): dodatnia =
    wymiennik wspiera cel, ujemna = działa przeciw celowi (np. zamknięty
    bypass w chłodną letnią noc)."""
    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        super().__init__(coordinator, slave)
        self._attr_name = "Rekuperator Bilans Termiczny"
        self._attr_unique_id = f"thessla_recovery_power_{slave}"
        self._attr_icon = "mdi:scale-balance"
        self._attr_native_unit_of_measurement = "kW"
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._goal = None
        self._status = None
        self._status_text = None
        self._dt_reku = None

    @property
    def extra_state_attributes(self):
        return {
            "cel": self._goal,
            "status": self._status,
            "status_opis": self._status_text,
            "dt_wymiennik": self._dt_reku,
        }

    def _recalc(self):
        p_kw, goal, dt = self._beneficial_power_kw()
        self._goal, self._dt_reku = goal, dt
        self._status, self._status_text = self._benefit_status(p_kw, goal)
        self._attr_native_value = p_kw


class RekuCOPSensor(_BaseComputedSensor):
    """Wskaźnik korzyści termicznej = moc korzystna [kW] / pobór wentylatorów [kW].
    Bezwymiarowy, ZE ZNAKIEM: dodatni = wymiennik wspiera cel, ujemny = działa
    przeciw celowi (np. lato, bypass nie zadziałał → nawiew cieplejszy od
    czerpni). Niedostępny tylko przy braku danych / zerowym przepływie /
    braku poboru mocy — nie chowa się przy pracy „pod prąd"."""

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int, power_entity: str | None):
        super().__init__(coordinator, slave)
        self._attr_name = "Rekuperator Wskaźnik Korzyści Termicznej"
        self._attr_unique_id = f"thessla_cop_{slave}"
        self._attr_icon = "mdi:scale-balance"
        self._attr_native_unit_of_measurement = None
        # Bezwymiarowy → bez jednostki HA rysowałby historię jako kategorie
        # (kolorowe paski) zamiast wykresu; state_class=measurement mówi HA
        # „to ciągły pomiar" → wykres liniowy + statystyki długoterminowe.
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._power_entity = power_entity
        self._last_power_val = None
        self._last_power_unit = None
        self._goal = None
        self._status = None
        self._status_text = None
        self._beneficial_kw = None

    @property
    def extra_state_attributes(self):
        return {
            "cel": self._goal,
            "status": self._status,
            "status_opis": self._status_text,
            "moc_korzystna_kw": self._beneficial_kw,
            "power_entity": self._power_entity,
            "power_value_raw": self._last_power_val,
            "power_unit": self._last_power_unit,
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        # nasłuch zmian sensora mocy - BEZPIECZNIE w event loop
        if self._power_entity:
            @callback
            def _on_power_change(event):
                self._recalc()
                self.async_write_ha_state()

            unsub = async_track_state_change_event(
                self.hass,
                [self._power_entity],
                _on_power_change,
            )
            self.async_on_remove(unsub)

    def _read_power_kw(self) -> float | None:
        """Czyta sensor mocy z HA, zwraca w kW (auto-konwersja W→kW)."""
        if not self._power_entity:
            return None
        st = self.hass.states.get(self._power_entity)
        if not st:
            return None

        unit = (st.attributes.get("unit_of_measurement") or "").strip()
        self._last_power_unit = unit

        try:
            val = float(st.state)
        except (TypeError, ValueError):
            self._last_power_val = st.state
            return None

        self._last_power_val = val
        u = unit.lower()

        if u in ("w", "watt"):
            return val / 1000.0
        if u == "kw":
            return val
        if "kwh" in u:
            _LOGGER.warning(
                "Wybrany sensor '%s' podaje energię (%s), a nie moc. COP wymaga mocy chwilowej w W/kW.",
                self._power_entity, unit
            )
            return None
        # Brak/inna jednostka — traktuj jako kW (log diagnostyczny)
        _LOGGER.debug("Sensor mocy '%s' ma jednostkę '%s' – przyjmuję jako kW.", self._power_entity, unit)
        return val

    def _recalc(self):
        p_ben, goal, _dt = self._beneficial_power_kw()
        p_fan = self._read_power_kw()
        self._goal = goal
        self._beneficial_kw = p_ben
        self._status, self._status_text = self._benefit_status(p_ben, goal)

        if p_ben is None or p_fan is None or p_fan <= 0:
            self._attr_native_value = None
            return
        # ZE ZNAKIEM — ujemny wynik jest sygnałem diagnostycznym (praca „pod prąd"),
        # więc nie chowamy go do 'unavailable'.
        self._attr_native_value = round(p_ben / p_fan, 2)


# =============================
#  FPX pre-heater (anti-freeze)
# =============================

# Heat that warms air by 1 K at a flow of 1 m³/h: ρ·cp / 3600 ≈ 1.2 · 1005 / 3600 W.
AIR_HEAT_W_PER_M3H_K = 0.335
# Without heating, the air behind the FPX is ~0.7–0.8 K warmer than at the intake
# probe (fans and casing). That rise is not the heater's, so it is subtracted...
FPX_RISE_WITHOUT_HEATING_K = 0.75
# ...and below this rise the heater is taken as off.
FPX_HEATING_RISE_K = 1.0
# The FPX holds about +1 °C behind itself; warmer air there is not its doing.
FPX_MAX_TEMP_BEHIND_C = 2.5
# The heater pulses on and off within a minute, so its power is shown as a mean.
FPX_AVERAGE_WINDOW_S = 300

FPX_STAGES = {0: "Wyłączony", 1: "FPX1", 2: "FPX2"}


class RekuFpxPowerSensor(_BaseComputedSensor):
    """Estimated electrical power of the FPX pre-heater [W], a 5-minute mean.

    The unit reports no FPX power, and neither 4192 (FPX system engaged) nor 4198
    (FPX stage) says whether the heater is on right now: both stay on for days while
    it is idle. Its effect shows in the temperature rise across it, from the intake
    probe to the probe behind it (TZ2): P = 0.335 · flow · (rise − 0.75 K).

    Checked against the unit's plug meter over 15.11–13.12.2026 (intake down to
    −14.7 °C): energy within 2 % and ~16 W mean hourly error in frost, while in a
    light frost at low airflow it reads ~20 % low (tens of watts).
    """

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        super().__init__(coordinator, slave)
        self._attr_name = "Rekuperator Moc FPX"
        self._attr_unique_id = f"thessla_fpx_power_{slave}"
        self._attr_icon = "mdi:heat-wave"
        self._attr_device_class = SensorDeviceClass.POWER
        self._attr_native_unit_of_measurement = UnitOfPower.WATT
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._samples: deque[tuple[float, float]] = deque()
        self._instant_w = None
        self._rise_k = None

    @property
    def extra_state_attributes(self):
        return {
            "moc_chwilowa": self._instant_w,
            "przyrost_temperatury": self._rise_k,
            "grzeje": bool(self._attr_native_value),
        }

    def _instant_power_w(self) -> float | None:
        intake = self._read_temp_czerpnia()
        behind_fpx = self._read_temp_behind_fpx()
        flow = self._read_flow_nawiew()
        if None in (intake, behind_fpx, flow):
            self._rise_k = None
            return None
        rise = behind_fpx - intake
        self._rise_k = round(rise, 1)
        fpx_engaged = self.coordinator.safe_data.holding.get(4192) != 0  # unknown → don't rule it out
        if flow <= 0 or not fpx_engaged:
            return 0.0
        if rise <= FPX_HEATING_RISE_K or behind_fpx > FPX_MAX_TEMP_BEHIND_C:
            return 0.0
        return AIR_HEAT_W_PER_M3H_K * flow * (rise - FPX_RISE_WITHOUT_HEATING_K)

    def _recalc(self):
        now = time.monotonic()
        instant = self._instant_power_w()
        self._instant_w = None if instant is None else round(instant)
        if instant is not None:
            self._samples.append((now, instant))
        while self._samples and now - self._samples[0][0] > FPX_AVERAGE_WINDOW_S:
            self._samples.popleft()
        self._attr_native_value = round(fmean(w for _, w in self._samples)) if self._samples else None


class RekuFpxStageSensor(_BaseComputedSensor):
    """FPX anti-freeze stage (holding 4198): Wyłączony / FPX1 / FPX2.

    Replaces the former binary sensor, which showed both stages as plain "on". The
    stage says the FPX system is engaged, not that the heater draws power right now;
    that is the "Moc FPX" sensor.
    """

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        super().__init__(coordinator, slave)
        self._attr_name = "Rekuperator FPX tryb"
        self._attr_unique_id = f"thessla_fpx_stage_{slave}"
        self._attr_icon = "mdi:snowflake-thermometer"
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = list(FPX_STAGES.values())

    def _recalc(self):
        self._attr_native_value = FPX_STAGES.get(self.coordinator.safe_data.holding.get(4198))


# =============================
#  Harmonogram trybu AUTO (regs 16-180)
# =============================

class RekuScheduleSensor(SensorEntity):
    """Weekly Auto schedule parsed into attributes for the card.

    Base schedule = 4 time-slots/day/season (start [BCD GGMM] + intensity %/target
    temp [0xAATT]); airing schedule = one start time/day/season. Exposed as nested
    attributes (summer/winter → 7 days) so the card can draw the timeline + calendar.
    """
    _attr_should_poll = False

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        self.coordinator = coordinator
        self._slave = slave
        self._attr_name = "Rekuperator Harmonogram"
        self._attr_icon = "mdi:calendar-clock"
        self._attr_unique_id = f"thessla_schedule_{slave}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"{slave}")},
            "name": "Rekuperator Thessla",
            "manufacturer": "Thessla Green",
            "model": "Modbus Rekuperator",
        }

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @staticmethod
    def _bcd(b: int) -> int:
        return (b >> 4) * 10 + (b & 0xF)

    def _time(self, v):
        # BCD [GGMM]; 0x2400 / 0xA200 are the "disabled" sentinels.
        if v is None or v in (0x2400, 0xA200):
            return None
        return f"{self._bcd(v >> 8):02d}:{self._bcd(v & 0xFF):02d}"

    def _season(self, h, tbase, ibase, abase):
        days = []
        for d in range(7):
            slots = []
            for s in range(4):
                start = self._time(h.get(tbase + d * 4 + s))
                it = h.get(ibase + d * 4 + s)
                if start is not None and it is not None:
                    slots.append({"start": start, "i": it >> 8, "t": (it & 0xFF) / 2})
            days.append({"slots": slots, "airing": self._time(h.get(abase + d * 4))})
        return days

    @property
    def native_value(self):
        season = self.coordinator.safe_data.holding.get(4209)
        return "Zima" if season == 1 else "Lato" if season == 0 else None

    @property
    def extra_state_attributes(self):
        h = self.coordinator.safe_data.holding
        if 16 not in h:  # schedule not read yet
            return {}
        return {
            "season": "winter" if h.get(4209) == 1 else "summer",
            "airing_duration": h.get(4233),   # min
            "airing_intensity": h.get(4230),  # %
            "summer": self._season(h, 16, 72, 128),
            "winter": self._season(h, 44, 100, 156),
        }

    async def async_added_to_hass(self):
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))


# =============================
#  Zegar centrali (regs 0-3)
# =============================

class _ClockEntityBase(SensorEntity):
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        self.coordinator = coordinator
        self._slave = slave
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"{slave}")},
            "name": "Rekuperator Thessla",
            "manufacturer": "Thessla Green",
            "model": "Modbus Rekuperator",
        }

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self.coordinator.device_clock() is not None

    async def async_added_to_hass(self):
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))


class RekuDeviceClockSensor(_ClockEntityBase):
    """Date and time the unit's own clock shows (its weekly schedule runs on it).

    The unit stores no time zone, so its reading is shown as HA local time: a clock
    left on summer time therefore appears one hour ahead of reality.
    """

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        super().__init__(coordinator, slave)
        self._attr_name = "Rekuperator Zegar centrali"
        self._attr_icon = "mdi:clock-outline"
        self._attr_device_class = SensorDeviceClass.TIMESTAMP
        self._attr_unique_id = f"thessla_device_clock_{slave}"

    @property
    def native_value(self):
        device_time = self.coordinator.device_clock()
        if device_time is None:
            return None
        return device_time.replace(microsecond=0, tzinfo=dt_util.get_default_time_zone())


class RekuClockOffsetSensor(_ClockEntityBase):
    """How far the unit's clock is from HA's local time, in seconds (positive = ahead).

    About +3600 s after the autumn time change means the unit is still on summer time.
    Measured against the moment the clock registers were read, so the poll duration
    does not distort it.
    """

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        super().__init__(coordinator, slave)
        self._attr_name = "Rekuperator Odchyłka zegara"
        self._attr_icon = "mdi:clock-alert-outline"
        self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_unique_id = f"thessla_clock_offset_{slave}"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.safe_data.clock_read_at is not None

    @property
    def native_value(self):
        return self.coordinator.clock_offset_seconds()

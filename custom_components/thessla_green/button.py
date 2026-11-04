from __future__ import annotations
import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import DOMAIN
from .clock import CLOCK_ADDRESS, encode_device_clock
from .coordinator import ThesslaGreenCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    modbus_data = hass.data[DOMAIN][entry.entry_id]
    coordinator: ThesslaGreenCoordinator = modbus_data["coordinator"]
    async_add_entities([RekuClockSyncButton(coordinator=coordinator, slave=modbus_data["slave"])])


class RekuClockSyncButton(ButtonEntity):
    """Set the unit's clock to HA's current local time (registers 0-3 in one write).

    HA local time already follows daylight saving, so pressing this after a time
    change also moves the unit to the new offset. Pressing it does nothing else:
    the weekly schedule and all settings stay as they are.
    """

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: ThesslaGreenCoordinator, slave: int):
        self.coordinator = coordinator
        self._slave = slave
        self._attr_name = "Rekuperator Synchronizuj zegar z HA"
        self._attr_icon = "mdi:clock-check-outline"
        self._attr_unique_id = f"thessla_clock_sync_{slave}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"{slave}")},
            "name": "Rekuperator Thessla",
            "manufacturer": "Thessla Green",
            "model": "Modbus Rekuperator",
        }

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    async def async_press(self) -> None:
        local_now = dt_util.now()
        registers = encode_device_clock(local_now)
        try:
            await self.coordinator.controller.write_registers(CLOCK_ADDRESS, registers)
        except Exception as e:  # noqa: BLE001
            raise HomeAssistantError(f"Nie udało się ustawić zegara rekuperatora: {e}") from e
        _LOGGER.info("Rekuperator clock set to %s", local_now.strftime("%Y-%m-%d %H:%M:%S"))
        await self.coordinator.async_request_refresh()

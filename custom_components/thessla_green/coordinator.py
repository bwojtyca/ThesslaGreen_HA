import dataclasses
import logging
from datetime import timedelta

from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .clock import CLOCK_ADDRESS, CLOCK_REGISTER_COUNT, decode_device_clock
from .const import DOMAIN
from .modbus_controller import ThesslaGreenModbusController, ControllerData

_LOGGER = logging.getLogger(__name__)


class ThesslaGreenCoordinator(DataUpdateCoordinator[ControllerData]):

    def __init__(self, hass, controller: ThesslaGreenModbusController, scan_interval: int):
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.controller = controller

    async def _async_update_data(self):
        try:
            return await self.controller.fetch_data()
        except Exception as error:
            raise UpdateFailed(error)

    @property
    def safe_data(self) -> ControllerData:
        return self.data or ControllerData()

    def device_clock(self):
        """Device wall-clock time from the last poll, naive (no time zone), or None."""
        holding = self.safe_data.holding
        return decode_device_clock([holding.get(CLOCK_ADDRESS + i) for i in range(CLOCK_REGISTER_COUNT)])

    def clock_offset_seconds(self) -> int | None:
        """Device clock minus HA local time at the moment of the read (positive = ahead)."""
        device_time = self.device_clock()
        read_at = self.safe_data.clock_read_at
        if device_time is None or read_at is None:
            return None
        local_time_at_read = dt_util.as_local(dt_util.utc_from_timestamp(read_at)).replace(tzinfo=None)
        return round((device_time - local_time_at_read).total_seconds())

    @callback
    def apply_optimistic(self, address: int, value, input_type: str = "holding") -> None:
        """Reflect a just-written value in the cache immediately and notify entities,
        WITHOUT a Modbus round-trip. Writes are what the register will read back, so
        the UI updates instantly instead of waiting for the next full poll; the
        scheduled refresh reconciles derived values afterwards."""
        cur = self.data
        if cur is None:
            return
        # replace() keeps every other field (discrete inputs, clock read time);
        # building a fresh ControllerData here used to drop them until the next poll.
        new = dataclasses.replace(cur, holding=dict(cur.holding), coil=dict(cur.coil))
        if input_type == "coil":
            new.coil[address] = bool(value)
        else:
            new.holding[address] = int(value)
        self.async_set_updated_data(new)

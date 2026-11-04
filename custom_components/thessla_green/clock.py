"""Device real-time clock of the AirPack (holding registers 0-3).

The four registers hold the controller's local date and time in BCD:
  0: [RRMM] year within the century, month
  1: [DDTT] day of month, weekday (0 = Monday ... 6 = Sunday)
  2: [GGmm] hour, minute
  3: [sscc] second, hundredths of a second
The protocol requires all four to be read and written together. The unit has no
daylight-saving setting, so its clock stays on whatever offset it was last set to;
the weekly Auto schedule runs on this clock.

The unit does not keep hundredths: it always reports them as 00, and a write with a
non-zero value STOPS its clock (seen on firmware 4.92.7, 4.11.2026: written .16, the
clock stood still until set again on the panel; the same write with .00 runs fine).
So writes always carry 00 hundredths and should be aligned to a whole second.

Kept free of Home Assistant imports so it can be tested on its own.
"""
from __future__ import annotations

from datetime import datetime

CLOCK_ADDRESS = 0
CLOCK_REGISTER_COUNT = 4


def _from_bcd(byte: int) -> int:
    return (byte >> 4) * 10 + (byte & 0xF)


def _to_bcd(number: int) -> int:
    return ((number // 10) << 4) | (number % 10)


def _pack(high: int, low: int) -> int:
    return (_to_bcd(high) << 8) | _to_bcd(low)


def decode_device_clock(registers: list[int] | None) -> datetime | None:
    """Device time as a naive datetime, or None if the registers are missing or invalid."""
    if not registers or len(registers) != CLOCK_REGISTER_COUNT or None in registers:
        return None
    date_register, day_register, time_register, seconds_register = registers
    try:
        return datetime(
            year=2000 + _from_bcd(date_register >> 8),
            month=_from_bcd(date_register & 0xFF),
            day=_from_bcd(day_register >> 8),
            hour=_from_bcd(time_register >> 8),
            minute=_from_bcd(time_register & 0xFF),
            second=_from_bcd(seconds_register >> 8),
            microsecond=_from_bcd(seconds_register & 0xFF) * 10_000,
        )
    except ValueError:
        return None


def encode_device_clock(moment: datetime) -> list[int]:
    """Registers 0-3 for the given wall-clock time, hundredths always 00 (see above)."""
    return [
        _pack(moment.year % 100, moment.month),
        _pack(moment.day, moment.weekday()),
        _pack(moment.hour, moment.minute),
        _pack(moment.second, 0),
    ]

#
# Home Assistant Custom Component: Enpal Webparser
#
# File: counter_guard.py
#
# Description:
#   Guards energy counters against implausible jumps. The Enpal box
#   occasionally delivers a wrong register for one read cycle (e.g. a daily
#   counter showing the lifetime export reading for ~15 s). A
#   total_increasing sensor would turn that into a permanent spike in the
#   Energy dashboard, so such jumps are held back until they are confirmed.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

from typing import Any, Optional

# Highest power a home installation can plausibly move through one counter.
# A 3 x 63 A grid connection is ~43 kW; the margin keeps legitimate values
# far away from the limit while a register mix-up (thousands of kWh in a few
# seconds) is still caught.
MAX_PLAUSIBLE_POWER_KW = 100.0

# Changes up to this many kWh always pass (rounding, small dips of
# calculated counters, first value after a short gap).
TOLERANCE_KWH = 0.1

# A jump that persists this long (every later value consistent with it) is
# real, e.g. a counter reset at midnight or a replaced inverter.
CONFIRM_SECONDS = 120.0

_KWH_FACTOR = {"Wh": 0.001, "kWh": 1.0, "MWh": 1000.0}


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


class CounterJumpGuard:
    """Hold back implausible jumps of a total_increasing energy counter.

    A value is plausible when it rises by at most MAX_PLAUSIBLE_POWER_KW
    times the time since the last accepted value, and falls by at most
    TOLERANCE_KWH. An implausible value is held back: the last accepted value
    stays visible. If the following values stay consistent with the jump for
    CONFIRM_SECONDS, the jump is accepted.
    """

    def __init__(self, unit: Optional[str]):
        self._factor = _KWH_FACTOR.get(unit or "kWh")
        self._accepted: Any = None      # value as delivered (may be a string)
        self._accepted_num: Optional[float] = None
        self._accepted_at: float = 0.0
        self._pending_num: Optional[float] = None
        self._pending_since: float = 0.0
        self._pending_at: float = 0.0
        self.rejected: Any = None       # last held-back value, for diagnostics

    @property
    def holding(self) -> bool:
        return self.rejected is not None

    @property
    def accepted(self) -> Any:
        return self._accepted

    def _plausible(self, value: float, base: float, dt: float) -> bool:
        delta_kwh = (value - base) * self._factor
        allowed_rise = MAX_PLAUSIBLE_POWER_KW * max(dt, 0.0) / 3600 + TOLERANCE_KWH
        return -TOLERANCE_KWH <= delta_kwh <= allowed_rise

    def update(self, value: Any, now: float) -> bool:
        """Feed a new reading. Returns True when it is accepted."""
        number = _number(value)
        if self._factor is None or number is None:
            return True  # not a counter we understand: never interfere
        if self._accepted_num is None or self._plausible(
                number, self._accepted_num, now - self._accepted_at):
            self._accept(value, number, now)
            return True
        if self._pending_num is not None and self._plausible(
                number, self._pending_num, now - self._pending_at):
            self._pending_num, self._pending_at = number, now
            if now - self._pending_since >= CONFIRM_SECONDS:
                self._accept(value, number, now)
                return True
        else:
            self._pending_num = number
            self._pending_since = self._pending_at = now
        self.rejected = value
        return False

    def _accept(self, value: Any, number: float, now: float) -> None:
        self._accepted, self._accepted_num, self._accepted_at = value, number, now
        self._pending_num = None
        self.rejected = None

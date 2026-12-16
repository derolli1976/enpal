#
# Home Assistant Custom Component: Enpal Webparser
#
# File: last_known_data.py
#
# Description:
#   Bridges short outages of the Enpal Box with the last known values.
#   A failed update returns the last good data only for a few update
#   intervals; after that it fails, so the entities become unavailable
#   instead of showing old values as if they were current.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

import logging
import time
from typing import Any, Dict, List, Optional

from homeassistant.helpers.update_coordinator import UpdateFailed

_LOGGER = logging.getLogger(__name__)

# Failed updates return the last known values for at most this many update
# intervals after they arrived (default interval 60 s: 3 minutes).
MAX_STALE_INTERVALS = 3

# Set on sensor dicts that repeat the last known values (see mark_stale):
# they are no new reading, so nothing may be derived from them (energy
# integration, confirming a held-back counter jump).
STALE_KEY = "stale"


def mark_stale(sensors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Copies of *sensors* flagged as repeated readings."""
    return [{**sensor, STALE_KEY: True} for sensor in sensors]


class LastKnownData:
    """Last good data of a coordinator, kept for a short outage.

    ``store`` records data from a poll or a push. ``fallback`` returns it
    for a failed update as long as it is at most *max_age* seconds old and
    raises ``UpdateFailed`` otherwise (and when there is no data yet).
    """

    def __init__(self, name: str, max_age: float) -> None:
        self._name = name
        self._max_age = max_age
        self._data: Any = None
        self._received: Optional[float] = None

    def store(self, data: Any, now: Optional[float] = None) -> Any:
        """Remember good data; returns *data*."""
        self._data = data
        self._received = time.monotonic() if now is None else now
        return data

    def fallback(self, err: Exception, now: Optional[float] = None) -> Any:
        """Last good data for a failed update, or UpdateFailed."""
        now = time.monotonic() if now is None else now
        _LOGGER.debug("[Enpal] %s update failed", self._name, exc_info=err)
        if not self._data or self._received is None:
            raise UpdateFailed(f"{self._name} update failed: {err}") from err
        age = now - self._received
        if age > self._max_age:
            raise UpdateFailed(
                f"{self._name} update failed, no new data for {age:.0f} s: {err}"
            ) from err
        _LOGGER.warning(
            "[Enpal] %s update failed, keeping the last known values from %.0f s "
            "ago (for up to %.0f s): %s",
            self._name, age, self._max_age, err,
        )
        return self._data

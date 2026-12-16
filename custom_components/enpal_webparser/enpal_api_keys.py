#
# Home Assistant Custom Component: Enpal Webparser
#
# File: enpal_api_keys.py
#
# Description:
#   Tracks the set of value keys the Enpal API offers. Enpal does not publish
#   a changelog of the keys; comparing the list on every start with the one
#   stored last time makes new and removed keys visible in the log.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1


def storage_key(entry_id: str) -> str:
    return f"{DOMAIN}.enpal_api_keys.{entry_id}"


def diff_keys(previous: Optional[Iterable[str]], current: Iterable[str]) -> Tuple[List[str], List[str]]:
    """(added, removed) keys; both empty when there is no previous list."""
    if previous is None:
        return [], []
    old, new = set(previous), set(current)
    return sorted(new - old), sorted(old - new)


def make_key_tracker(hass: HomeAssistant, entry_id: str):
    """Callback for the API client that logs and stores key list changes."""
    store: Store = Store(hass, STORAGE_VERSION, storage_key(entry_id))

    async def _on_keys(keys: List[Dict[str, Any]]) -> None:
        device_types = {k["key"]: k.get("deviceType") for k in keys}
        current = sorted(device_types)
        stored = await store.async_load()
        previous = stored.get("keys") if isinstance(stored, dict) else None

        if previous is None:
            _LOGGER.info("[Enpal API] The box offers %d value keys", len(current))
        else:
            added, removed = diff_keys(previous, current)
            if added:
                _LOGGER.info("[Enpal API] New value keys since last start: %s", ", ".join(added))
            if removed:
                _LOGGER.info("[Enpal API] Value keys no longer offered: %s", ", ".join(removed))
            if not added and not removed:
                _LOGGER.debug("[Enpal API] Key list unchanged (%d keys)", len(current))

        if previous is None or sorted(previous) != current:
            await store.async_save({"keys": current, "device_types": device_types})

    return _on_keys


async def async_remove_key_store(hass: HomeAssistant, entry_id: str) -> None:
    await Store(hass, STORAGE_VERSION, storage_key(entry_id)).async_remove()

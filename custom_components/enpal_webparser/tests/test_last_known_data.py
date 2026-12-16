#
# Tests for Enpal Webparser - last_known_data.py
#
# The last known values bridge short outages only; after that the update
# fails so the entities become unavailable instead of freezing.
#

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.enpal_webparser.last_known_data import (
    STALE_KEY,
    LastKnownData,
    mark_stale,
)


def test_no_data_yet_fails_with_the_cause():
    err = ConnectionError("box unreachable")
    with pytest.raises(UpdateFailed, match="box unreachable") as raised:
        LastKnownData("Enpal Box", 180).fallback(err, now=0)
    assert raised.value.__cause__ is err


def test_empty_data_counts_as_no_data():
    last_known = LastKnownData("Enpal Box", 180)
    last_known.store([], now=0)
    with pytest.raises(UpdateFailed):
        last_known.fallback(ValueError("x"), now=1)


def test_bridges_failures_within_max_age(caplog):
    last_known = LastKnownData("Enpal Box", 180)
    data = [{"name": "a", "value": 1}]
    assert last_known.store(data, now=100) is data

    assert last_known.fallback(ValueError("timeout"), now=160) is data
    assert last_known.fallback(ValueError("timeout"), now=280) is data
    assert "keeping the last known values from 60 s ago" in caplog.text


def test_fails_once_data_is_older_than_max_age():
    last_known = LastKnownData("Enpal Box", 180)
    last_known.store([{"name": "a"}], now=100)
    err = ValueError("timeout")
    with pytest.raises(UpdateFailed, match="no new data for 181 s") as raised:
        last_known.fallback(err, now=281)
    assert raised.value.__cause__ is err
    # It keeps failing until new data arrives.
    with pytest.raises(UpdateFailed):
        last_known.fallback(err, now=900)


def test_new_data_restarts_the_grace():
    """A push between failed polls keeps the data fresh."""
    last_known = LastKnownData("Enpal Box", 180)
    last_known.store([{"name": "a", "value": 1}], now=0)
    pushed = [{"name": "a", "value": 2}]
    last_known.store(pushed, now=170)
    assert last_known.fallback(ValueError("poll failed"), now=300) is pushed


def test_mark_stale_flags_copies():
    sensors = [{"name": "a", "value": 1}, {"name": "b", "value": 2}]
    stale = mark_stale(sensors)
    assert [s[STALE_KEY] for s in stale] == [True, True]
    assert [s["value"] for s in stale] == [1, 2]
    assert all(STALE_KEY not in s for s in sensors)

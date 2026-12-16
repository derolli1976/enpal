import pytest
from pathlib import Path


@pytest.fixture(autouse=True)
def short_enrol_wait(monkeypatch):
    """Keep the window check's wait for a starting box short in tests."""
    from custom_components.enpal_webparser import enpal_api_flow

    monkeypatch.setattr(enpal_api_flow, "ENROL_WAIT_UNREACHABLE", 1.5)
    monkeypatch.setattr(enpal_api_flow, "ENROL_WAIT_OPEN", 0.4)
    monkeypatch.setattr(enpal_api_flow, "ENROL_POLL_INTERVAL", 0.05)
    monkeypatch.setattr(enpal_api_flow, "ENROL_POLL_TIMEOUT", 1)


@pytest.fixture
def real_html():
    fixture_path = Path(__file__).parent / "fixtures" / "deviceMessages.html"
    with fixture_path.open("r", encoding="utf-8") as f:
        return f.read()


@pytest.fixture
def real_html_851():
    """deviceMessages page of Enpal firmware 8.51 (extra "Notes" column)."""
    fixture_path = Path(__file__).parent / "fixtures" / "deviceMessages851.html"
    with fixture_path.open("r", encoding="utf-8") as f:
        return f.read()
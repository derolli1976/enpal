#
# Tests for Enpal Webparser - firmware version detection
#
# Unit tests for parse_firmware_version and firmware_supports_websocket.
#
# To run: pytest custom_components/enpal_webparser/tests/test_firmware.py
#

from custom_components.enpal_webparser.utils import (
    parse_firmware_version,
    firmware_supports_websocket,
)


def test_parse_firmware_version_from_html_snippet():
    """Version is extracted from the deviceMessages sidebar anchor text."""
    html = (
        '<a href="" class="nav-item"><span class="navbar-brand"></span>'
        "Solar Rel. 8.46.4-355926 (21.05.2025)</a>"
    )
    assert parse_firmware_version(html) == "8.46.4"


def test_parse_firmware_version_850():
    html = "Solar Rel. 8.50.1-773465 (01.06.2026)"
    assert parse_firmware_version(html) == "8.50.1"


def test_parse_firmware_version_real_html(real_html):
    """The bundled fixture exposes a parseable firmware version."""
    version = parse_firmware_version(real_html)
    assert version is not None
    assert version.startswith("8.")


def test_parse_firmware_version_missing():
    assert parse_firmware_version("") is None
    assert parse_firmware_version(None) is None
    assert parse_firmware_version("<html>no version here</html>") is None


def test_firmware_supports_websocket_true():
    assert firmware_supports_websocket("8.50") is True
    assert firmware_supports_websocket("8.50.1-773465".split("-")[0]) is True
    assert firmware_supports_websocket("8.51.0") is True
    assert firmware_supports_websocket("9.0.0") is True


def test_firmware_supports_websocket_false():
    assert firmware_supports_websocket("8.46.4") is False
    assert firmware_supports_websocket("8.49") is False
    assert firmware_supports_websocket("7.99.9") is False


def test_firmware_supports_websocket_unknown():
    assert firmware_supports_websocket(None) is None
    assert firmware_supports_websocket("") is None
    assert firmware_supports_websocket("not-a-version") is None


def test_firmware_supports_websocket_custom_minimum():
    assert firmware_supports_websocket("8.46", min_version=(8, 40)) is True
    assert firmware_supports_websocket("8.30", min_version=(8, 40)) is False


def test_html_mode_broken_threshold():
    """HTML mode still works on 8.50 but breaks from 8.51 on."""
    from custom_components.enpal_webparser.const import HTML_MODE_BROKEN_FIRMWARE

    assert firmware_supports_websocket("8.50.1", HTML_MODE_BROKEN_FIRMWARE) is False
    assert firmware_supports_websocket("8.51.0", HTML_MODE_BROKEN_FIRMWARE) is True
    assert firmware_supports_websocket("9.0.0", HTML_MODE_BROKEN_FIRMWARE) is True
    # Unknown firmware must not trigger the repair issue.
    assert firmware_supports_websocket(None, HTML_MODE_BROKEN_FIRMWARE) is None



def test_parse_firmware_version_smart_energy_manager():
    """Firmware 8.53+ names the product instead of 'Solar Rel.' in the sidebar."""
    html = ('<div class="sidebar">Smart Energy Manager 8.53.2-1255764 (02.12.2026)</div>'
            "<title>Smart Energy Manager</title>")
    assert parse_firmware_version(html) == "8.53.2"


def test_product_name_alone_is_no_version():
    html = "<title>Smart Energy Manager</title><h1 class='product-name'>Smart Energy Manager</h1>"
    assert parse_firmware_version(html) is None


def test_is_enpal_web_page():
    from custom_components.enpal_webparser.utils import is_enpal_web_page

    assert is_enpal_web_page("<html><title>Smart Energy Manager</title></html>")
    assert is_enpal_web_page("<h1 class='bigger-text product-name'>Smart Energy Manager</h1>")
    assert is_enpal_web_page("Smart Energy Manager 8.53.2-1255764 (02.12.2026)")
    assert is_enpal_web_page("Solar Rel. 8.46.4-355926 (21.05.2025)")
    assert is_enpal_web_page('<h1 class="m-3">Device Messages</h1>')
    assert not is_enpal_web_page("<html><title>FRITZ!Box</title></html>")
    assert not is_enpal_web_page("")
    assert not is_enpal_web_page(None)


def test_html_mode_issue_depends_on_content(real_html_851):
    """8.51 lacks device tables over HTTP, 8.53 serves them again."""
    from custom_components.enpal_webparser.const import DEFAULT_GROUPS
    from custom_components.enpal_webparser.sensor import html_mode_lacks_device_data
    from custom_components.enpal_webparser.utils import parse_enpal_html_sensors

    site_only = [{"group": "Site Data"}, {"group": "Site Data"}]
    with_devices = site_only + [{"group": "Inverter"}]
    assert html_mode_lacks_device_data("8.51.0", site_only) is True
    assert html_mode_lacks_device_data("8.53.2", site_only) is True
    assert html_mode_lacks_device_data("8.53.2", with_devices) is False
    assert html_mode_lacks_device_data("8.50.1", site_only) is False
    assert html_mode_lacks_device_data(None, site_only) is False

    sensors = parse_enpal_html_sensors(real_html_851, DEFAULT_GROUPS, [])
    version = parse_firmware_version(real_html_851)
    assert html_mode_lacks_device_data(version, sensors) == (
        not any(s["group"] != "Site Data" for s in sensors)
    )

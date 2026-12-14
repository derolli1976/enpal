# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: config_flow.py
#
# Description:
#   Home Assistant config flow for Enpal Webparser integration.
#   Provides setup and options dialogs for configuring URL, interval, data source and wallbox control.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#
# Compatible with Home Assistant Core 2026.10 and later.
#
# See README.md for setup and usage instructions.
#

import asyncio
import logging
import re
from typing import Any, cast
from urllib.parse import urlparse

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api.enpal_api_client import EnpalApiError, host_from_url
from .discovery import discover_enpal_devices, quick_discover_enpal_devices
from .runtime import entry_runtime
from .enpal_api_flow import EnpalApiPskFlowMixin, entry_data_with_psk
from .utils import (
    box_base_url,
    firmware_supports_websocket,
    is_enpal_web_page,
    make_id,
    parse_enpal_html_sensors,
    parse_firmware_version,
)
from .const import (
    CONF_PSK,
    DATA_SOURCE_ENPAL_API,
    DEFAULT_INTERVAL,
    DEFAULT_URL,
    DOMAIN,
    WEBSOCKET_MIN_FIRMWARE,
)

_LOGGER = logging.getLogger(__name__)

# Data source choices of the setup and options forms: the official Enpal API
# first, then the unofficial and legacy ones. "auto" tries them in the same
# order (see resolve_auto_data_source). Labels come from the "selector"
# section of the translations, so they follow the language of the user.
DATA_SOURCES = ["auto", DATA_SOURCE_ENPAL_API, "websocket", "influxdb", "html"]

# Choice in the discovery step that leads to the manual URL entry ("none" was
# used by earlier versions and is still accepted).
MANUAL_CHOICE = "manual"


def wallbox_source_selector(sources: dict[str, str]) -> SelectSelector:
    """Dropdown of wallbox sensors; "auto" is translated, sensors keep their name."""
    return SelectSelector(
        SelectSelectorConfig(
            options=[{"value": key, "label": label} for key, label in sources.items()],
            translation_key="wallbox_source",
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def list_selector(options: list, translation_key: str) -> SelectSelector:
    """Radio list whose labels are translated in the user's language."""
    return SelectSelector(
        SelectSelectorConfig(
            options=options,
            translation_key=translation_key,
            mode=SelectSelectorMode.LIST,
        )
    )

# Masked input; the stored token is never sent to the form as its default.
TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

# Option keys whose values must never reach the log.
_SECRET_OPTION_KEYS = {"influx_token", CONF_PSK, "api_psk"}


def redact_options(values: dict[str, Any]) -> dict[str, Any]:
    return {k: ("**REDACTED**" if k in _SECRET_OPTION_KEYS and v else v) for k, v in values.items()}


def is_valid_enpal_url_format(url: str) -> bool:
    parsed = urlparse(url)
    try:
        # A netloc like "fd00::20e:c6ff:fe06:14d3" (IPv6 without brackets)
        # parses as host "fd00" with a broken port; reading it raises.
        parsed.port
    except ValueError:
        return False
    valid = (
        parsed.scheme == "http"
        and bool(parsed.hostname)
        and not any(c.isspace() for c in parsed.netloc)
    )
    _LOGGER.debug("[Enpal] URL format valid: %s -> %s", url, valid)
    return valid


def display_address(url: str) -> str:
    """What the forms show for a stored URL: the plain address of the box.

    "http://192.168.2.70/deviceMessages" -> "192.168.2.70" (sanitize_url
    builds the URL again). Any other URL is shown as it is.
    """
    try:
        host = host_from_url(url)
    except ValueError:
        return url
    return host if url == f"http://{host}/deviceMessages" else url


def sanitize_url(raw_url: str) -> tuple[str, str | None]:
    """URL of the deviceMessages page from what the user typed.

    A bare IP address or host name ("192.168.2.70") gets "http://" in front;
    the form asks for "URL / IP address".
    """
    url = raw_url.strip()
    if url and "://" not in url:
        if url.count(":") > 1 and "[" not in url:
            # A bare IPv6 address (issue #221). The form asks for an IPv4
            # address; IPv6 works as a URL with brackets.
            _LOGGER.warning("[Enpal] Bare IPv6 address rejected: %s", url)
            return url, "ipv6_without_brackets"
        url = "http://" + url
    if not url.endswith("/deviceMessages"):
        url = url.rstrip("/") + "/deviceMessages"
        _LOGGER.debug("[Enpal] URL adjusted to: %s", url)
    if not is_valid_enpal_url_format(url):
        _LOGGER.warning("[Enpal] Invalid URL format: %s", url)
        return url, "invalid_format"
    return url, None


# Seconds to open a connection. A box that is not there fails fast, a
# slow page of a box that answers still gets the full timeout.
CONNECT_TIMEOUT = 5


async def _fetch_html(session, url: str, timeout: int = 30) -> str | None:
    try:
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=timeout, connect=CONNECT_TIMEOUT)
        ) as response:
            if response.status != 200:
                _LOGGER.debug("[Enpal] %s answered HTTP %s", url, response.status)
                return None
            return await response.text()
    except Exception as e:
        _LOGGER.debug("[Enpal] %s not reachable: %s", url, e)
        return None


async def detect_box_interfaces(hass, url: str) -> tuple[bool, bool]:
    """Which interfaces the box offers: (web interface, Enpal API).

    The web interface is recognised by its start page, with the
    deviceMessages page as fallback for older firmware. The Enpal API is only
    probed when there is no web interface.
    """
    from .api.enpal_api_client import psk_status

    session = async_get_clientsession(hass)
    base = box_base_url(url)
    pages = (f"{base}/", f"{base}/deviceMessages")

    async def _api_answers() -> bool:
        try:
            await psk_status(session, host_from_url(url), timeout=10)
        except (EnpalApiError, ValueError) as err:
            _LOGGER.debug("[Enpal] Enpal API status endpoint not available: %s", err)
            return False
        return True

    # All probes at once: one after the other an unreachable address took
    # about a minute until the dialog showed the error.
    *htmls, api = await asyncio.gather(
        *(_fetch_html(session, page) for page in pages), _api_answers()
    )
    for page, html in zip(pages, htmls):
        if is_enpal_web_page(html):
            _LOGGER.info("[Enpal] Enpal Box web interface found at %s", page)
            return True, False
    if not api:
        return False, False
    _LOGGER.info("[Enpal] No deviceMessages page, but the Enpal API answers at %s", url)
    return False, True


async def resolve_auto_data_source(hass, url: str) -> str:
    """Data source for "auto": the Enpal API first, then WebSocket, then HTML.

    The Enpal API counts as available when its status endpoint answers; the
    PSK is set up in the steps that follow.
    """
    from .api.enpal_api_client import psk_status

    try:
        await psk_status(async_get_clientsession(hass), host_from_url(url), timeout=10)
    except (EnpalApiError, ValueError) as err:
        _LOGGER.debug("[Enpal] Auto-detect: Enpal API not available: %s", err)
    else:
        _LOGGER.info("[Enpal] Auto-detected data source: %s", DATA_SOURCE_ENPAL_API)
        return DATA_SOURCE_ENPAL_API
    return await resolve_fallback_data_source(hass, url)


async def resolve_fallback_data_source(hass, url: str) -> str:
    """Data source without the Enpal API: WebSocket, else HTML."""
    base_url = box_base_url(url)
    data_source = "websocket" if await detect_websocket_support(hass, base_url) else "html"
    _LOGGER.info("[Enpal] Auto-detected data source: %s", data_source)
    return data_source


async def validate_enpal_url(hass, url: str) -> bool:
    """Whether a box answers at the URL (deviceMessages page or Enpal API)."""
    device_messages, enpal_api = await detect_box_interfaces(hass, url)
    return device_messages or enpal_api


def wallbox_firmware_ok(firmware_version: str | None) -> bool:
    """Whether the wallbox can be controlled without the Enpal API.

    The integration then clicks the buttons of the /wallbox page of the box,
    which needs firmware 8.50 or newer. An unknown version is not rejected.
    """
    return firmware_supports_websocket(firmware_version, WEBSOCKET_MIN_FIRMWARE) is not False


def get_configure_step_schema(config: dict[str, Any]) -> vol.Schema:
    """Schema for the initial-setup configure step.

    The InfluxDB credential fields only appear after the expert data source
    has been selected (the form re-renders with a validation error first).
    """
    schema: dict[Any, Any] = {
        vol.Required("interval", default=cast(Any, config["interval"])): int,
        vol.Optional("data_source", default=cast(Any, config["data_source"])): list_selector(
            DATA_SOURCES, "data_source"
        ),
    }
    if config.get("data_source") == "influxdb" or config.get("influx_token"):
        # Empty keeps the stored token (process_user_input).
        schema[vol.Optional("influx_token")] = TOKEN_SELECTOR
        schema[vol.Optional(
            "influx_org", default=cast(Any, config.get("influx_org", "enpal"))
        )] = str
        schema[vol.Optional(
            "influx_bucket", default=cast(Any, config.get("influx_bucket", "solar"))
        )] = str
    return vol.Schema(schema)


async def validate_influx_settings(hass, url: str, user_input: dict[str, Any]) -> str | None:
    """Validate the InfluxDB expert settings with a test connection.

    Returns an error key for the options form, or None when the connection
    and a test query succeed.
    """
    from .api import EnpalInfluxClient

    token = (user_input.get("influx_token") or "").strip()
    if not token:
        return "influx_token_required"
    base_url = box_base_url(url)
    client = EnpalInfluxClient(
        base_url,
        token=token,
        org=(user_input.get("influx_org") or "enpal").strip(),
        bucket=(user_input.get("influx_bucket") or "solar").strip(),
        session=async_get_clientsession(hass),
    )
    try:
        if not await client.connect():
            return "influx_unreachable"
    finally:
        await client.close()
    return None


async def detect_websocket_support(hass, base_url: str) -> bool:
    """Detect if the Enpal box supports WebSocket connections.
    
    Args:
        hass: Home Assistant instance
        base_url: Base URL of Enpal box (e.g., http://192.168.2.70)
        
    Returns:
        True if WebSocket is available, False otherwise
    """
    try:
        from .api import EnpalWebSocketClient
        
        _LOGGER.info("[Enpal] Testing WebSocket support for %s", base_url)
        client = EnpalWebSocketClient(base_url, probe=True)
        
        try:
            connected = await client.connect()
            if connected:
                _LOGGER.info("[Enpal] WebSocket connection successful")
                return True
            else:
                _LOGGER.info("[Enpal] WebSocket connection failed")
                return False
        finally:
            await client.close()
            
    except Exception as e:
        _LOGGER.info("[Enpal] WebSocket not supported: %s", e)
        return False


def get_default_config(options: dict[str, Any] | None = None) -> dict[str, Any]:
    src = dict(options) if options is not None else {}
    return {
        "url": src.get("url", DEFAULT_URL),
        "interval": src.get("interval", DEFAULT_INTERVAL),
        "data_source": src.get("data_source", "auto"),  # auto, websocket, html, influxdb
        "wallbox_mode_source": src.get("wallbox_mode_source", "auto"),
        "wallbox_status_source": src.get("wallbox_status_source", "auto"),
        "influx_token": src.get("influx_token", ""),
        "influx_org": src.get("influx_org", "enpal"),
        "influx_bucket": src.get("influx_bucket", "solar"),
    }


async def get_firmware_version(hass, url: str) -> str | None:
    """Read the Enpal firmware version from the sidebar of the box.

    Uses the start page, with the deviceMessages page and then the status
    endpoint of the Enpal API as fallbacks. Returns the dotted version
    string (e.g. "8.53.2") or None if the box is unreachable or the version
    could not be parsed.
    """
    session = async_get_clientsession(hass)
    base = box_base_url(url)
    for page in (f"{base}/", f"{base}/deviceMessages"):
        version = parse_firmware_version(await _fetch_html(session, page))
        if version:
            _LOGGER.debug("[Enpal] Detected firmware version: %s", version)
            return version
    version = await _firmware_version_from_api(session, url)
    if version:
        _LOGGER.debug("[Enpal] Firmware version from the Enpal API status: %s", version)
        return version
    _LOGGER.debug("[Enpal] Could not detect the firmware version at %s", base)
    return None


async def _firmware_version_from_api(session, url: str) -> str | None:
    """Box version reported by the Enpal API status endpoint, if any."""
    from .api.enpal_api_client import psk_status

    try:
        status = await psk_status(session, host_from_url(url), timeout=10)
    except (EnpalApiError, ValueError):
        return None
    match = re.search(r"[0-9]+(?:\.[0-9]+)+", status.box_version or "")
    return match.group(0) if match else None


def get_firmware_warning(hass, version: str | None) -> str:
    """Build a localized warning when firmware is too old for WebSocket mode.

    Returns an empty string when the firmware is new enough or could not be
    determined, so the message can always be passed as a placeholder.
    """
    capable = firmware_supports_websocket(version, WEBSOCKET_MIN_FIRMWARE)
    if capable is not False:
        return ""

    min_version = f"{WEBSOCKET_MIN_FIRMWARE[0]}.{WEBSOCKET_MIN_FIRMWARE[1]}"
    language = hass.config.language or "en"
    if language == "de":
        return (
            f"⚠️ Achtung: Die erkannte Firmware deiner Enpal Box ist {version}. "
            f"Der WebSocket-Modus benötigt Firmware {min_version} oder neuer. "
            "Aktiviere den WebSocket-Modus nur, wenn deine Box mindestens diese "
            "Firmware hat, sonst funktioniert er wahrscheinlich nicht. "
            "Nutze in diesem Fall den HTML-Modus. Die Wallbox-Steuerung braucht "
            "ebenfalls diese Firmware."
        )
    return (
        f"⚠️ Warning: The detected firmware of your Enpal box is {version}. "
        f"WebSocket mode requires firmware {min_version} or newer. "
        "Only enable WebSocket mode if your box has at least this firmware, "
        "otherwise it will likely not work. Use HTML mode instead. Wallbox "
        "control needs this firmware as well."
    )


def _with_stored_sources(options: dict[str, str], entry) -> dict[str, str]:
    """Add the wallbox sources stored in *entry* that the box did not list.

    Without them a dropdown falls back to "auto", and saving the form would
    overwrite the stored source (for example one picked in the repair flow).
    """
    if entry is not None:
        for key in ("wallbox_mode_source", "wallbox_status_source"):
            stored = entry.options.get(key)
            if stored and stored not in options:
                options[stored] = stored
    return options


async def get_wallbox_source_options(
    hass, url: str, entry_id: str | None = None
) -> dict[str, str]:
    """Fetch the live Wallbox-group sensors and build selector options.

    Returns a mapping of make_id key -> human readable label, always including an
    "auto" entry and the sources stored in the entry. Without the box (or on
    older firmware without wallbox sensors) only those remain.

    A loaded entry lists the wallbox sensors it already has: from its Enpal
    API client, otherwise from its coordinator, which also holds what the
    WebSocket pushes (on firmware 8.51 /deviceMessages has no wallbox rows
    over HTTP). Only an entry that is not loaded reads /deviceMessages.
    """
    options: dict[str, str] = {"auto": "Auto-detect (recommended)"}
    entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
    runtime = entry_runtime(entry) if entry is not None else None
    api_client = runtime.api_client if runtime is not None else None
    coordinator = runtime.coordinator if runtime is not None else None
    from .api.enpal_api_client import EnpalLocalApiClient

    if isinstance(api_client, EnpalLocalApiClient):
        sensors = api_client.sensors()
    elif coordinator is not None and coordinator.data:
        sensors = coordinator.data
    else:
        sensors = None
    if sensors is not None:
        for sensor in sensors:
            name = sensor.get("name", "")
            key = make_id(name)
            if key and sensor.get("group") == "Wallbox":
                options[key] = name
        return _with_stored_sources(options, entry)
    try:
        session = async_get_clientsession(hass)
        async with session.get(url, timeout=30) as response:
            if response.status != 200:
                return options
            html = await response.text()
        sensors = parse_enpal_html_sensors(html)
        for sensor in sensors:
            name = sensor.get("name", "")
            key = make_id(name)
            if key:
                options[key] = name
    except Exception as e:
        _LOGGER.debug("[Enpal] Could not fetch wallbox source options: %s", e)
    return _with_stored_sources(options, entry)


def get_form_schema(
    config: dict[str, Any],
    wallbox_sources: dict[str, str] | None = None,
    offer_psk_actions: bool = False,
) -> vol.Schema:
    schema: dict[Any, Any] = {
        vol.Required("url", default=cast(Any, display_address(config["url"]))): str,
        vol.Required("interval", default=cast(Any, config["interval"])): int,
        vol.Optional("data_source", default=cast(Any, config["data_source"])): list_selector(
            DATA_SOURCES, "data_source"
        ),
    }

    # InfluxDB credentials: only shown once the expert data source is selected
    # (or already configured). Token and organisation are provided by Enpal on
    # request; the bucket is "solar" on all known boxes.
    if config.get("data_source") == "influxdb" or config.get("influx_token"):
        # Empty keeps the stored token (process_user_input).
        schema[vol.Optional("influx_token")] = TOKEN_SELECTOR
        schema[vol.Optional(
            "influx_org", default=cast(Any, config.get("influx_org", "enpal"))
        )] = str
        schema[vol.Optional(
            "influx_bucket", default=cast(Any, config.get("influx_bucket", "solar"))
        )] = str

    # Firmware 8.50+: let the user pick which raw Wallbox sensor provides the
    # charge mode / connection state. Only offered when the box reports
    # wallbox sensors or a source was picked before (more than "auto").
    if wallbox_sources and len(wallbox_sources) > 1:
        schema[vol.Optional(
            "wallbox_mode_source",
            default=cast(Any, config.get("wallbox_mode_source", "auto")),
        )] = wallbox_source_selector(wallbox_sources)
        schema[vol.Optional(
            "wallbox_status_source",
            default=cast(Any, config.get("wallbox_status_source", "auto")),
        )] = wallbox_source_selector(wallbox_sources)

    # Enpal API with a stored PSK: offer to set it up again or renew it.
    if offer_psk_actions:
        # Translated via the "selector" section, in the user's language.
        schema[vol.Optional("api_psk_action", default="keep")] = SelectSelector(
            SelectSelectorConfig(
                options=["keep", "setup", "renew"],
                translation_key="api_psk_action",
                mode=SelectSelectorMode.LIST,
            )
        )

    return vol.Schema(schema)


async def process_user_input(
    hass, user_input: dict[str, Any], stored: dict[str, Any] | None = None
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Check the options form and build the new options.

    *stored* are the current options of the entry: wallbox sources the form
    did not show (wallbox control was off when it opened) stay as they are.
    """
    stored = stored or {}
    errors: dict[str, str] = {}
    if not (user_input.get("influx_token") or "").strip() and stored.get("influx_token"):
        # The form never shows the stored token: an empty field keeps it.
        user_input = {**user_input, "influx_token": stored["influx_token"]}
    url_input = user_input["url"]
    url_checked, error = sanitize_url(url_input)

    if not error and not await validate_enpal_url(hass, url_checked):
        error = "unreachable"

    if error:
        errors["url"] = error

    if errors:
        return None, errors

    # Handle data source selection
    data_source = user_input.get("data_source", "auto")
    
    if data_source == "auto":
        # The Enpal API first; its PSK steps follow in the options flow.
        data_source = await resolve_auto_data_source(hass, url_checked)
    elif data_source == "websocket":
        # Validate WebSocket is actually available
        base_url = box_base_url(url_checked)
        if not await detect_websocket_support(hass, base_url):
            _LOGGER.warning("[Enpal] WebSocket selected but not available, falling back to HTML")
            data_source = "html"
    elif data_source == "influxdb":
        # Expert option: no fallback, validation errors are shown instead.
        error = await validate_influx_settings(hass, url_checked, user_input)
        if error:
            errors["data_source"] = error
            return None, errors

    return {
        **build_entry_options(url_checked, user_input, data_source),
        # Only the options form offers the wallbox sources.
        "wallbox_mode_source": user_input.get(
            "wallbox_mode_source", stored.get("wallbox_mode_source", "auto")),
        "wallbox_status_source": user_input.get(
            "wallbox_status_source", stored.get("wallbox_status_source", "auto")),
    }, {}



def build_entry_options(url: str, user_input: dict[str, Any], data_source: str) -> dict[str, Any]:
    """Options of a new config entry from the configure step."""
    return {
        "url": url,
        "interval": user_input["interval"],
        "data_source": data_source,
        "influx_token": user_input.get("influx_token", ""),
        "influx_org": user_input.get("influx_org", "enpal"),
        "influx_bucket": user_input.get("influx_bucket", "solar"),
    }


class EnpalConfigFlow(EnpalApiPskFlowMixin, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    # 1.2: without the options groups, excluded_groups and timeout;
    # 1.3: without use_wallbox (see async_migrate_entry).
    MINOR_VERSION = 3

    def __init__(self):
        """Initialize the config flow."""
        super().__init__()
        self._discovered_devices = []
        self._discovery_task: asyncio.Task | None = None
        self._pending_options: dict[str, Any] | None = None
        self._reload_on_remove: str | None = None

    # -- Enpal API PSK (setup and reauth) -------------------------------

    async def async_step_reauth(self, entry_data):
        """The box rejects the stored PSK (or has none set up)."""
        entry = self._get_reauth_entry()
        self._api_host = host_from_url(entry.options.get("url", DEFAULT_URL))
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        if user_input is not None:
            return await self.async_step_api_psk()
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"host": self._api_host or ""},
        )

    def _store_psk_without_reload(self, entry, psk_hex: str) -> None:
        """Persist the key at once, without reloading the entry.

        Reloading aborts every reauth flow of the entry (the new key would
        never be shown), so this flow reloads exactly once when it ends.
        The entry has no update listener: storing alone does not reload it.
        """
        if entry.data.get(CONF_PSK) == psk_hex:
            return
        self.hass.config_entries.async_update_entry(
            entry, data=entry_data_with_psk(dict(entry.data), psk_hex)
        )

    def _finish_reauth(self, entry):
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason="reauth_successful")

    async def _async_api_psk_done(self, psk_hex: str, new_key: bool):
        if self.source == config_entries.SOURCE_REAUTH:
            entry = self._get_reauth_entry()
            self._store_psk_without_reload(entry, psk_hex)
            if new_key:
                # Show the new key first; async_remove() reloads if the
                # dialog is closed instead of submitted.
                self._reload_on_remove = entry.entry_id
                self._api_shown_psk = psk_hex
                return await self.async_step_api_psk_show()
            return self._finish_reauth(entry)

        data = {"use_options_flow": True, CONF_PSK: psk_hex}
        if new_key:
            # Shown once in the success dialog so other clients (evcc,
            # ioBroker, ...) can be updated; the entry already holds it.
            return self.async_create_entry(
                title="Enpal Box",
                data=data,
                options=self._pending_options or {},
                description="enpal_api_new_psk",
                description_placeholders={"psk": psk_hex},
            )
        return self.async_create_entry(
            title="Enpal Box", data=data, options=self._pending_options or {}
        )

    async def _async_api_psk_shown(self):
        self._reload_on_remove = None
        return self._finish_reauth(self._get_reauth_entry())

    async def _async_api_psk_fallback(self):
        """Set up without the Enpal API; the repairs issue offers it later."""
        options = dict(self._pending_options or {})
        options["data_source"] = await resolve_fallback_data_source(self.hass, self._url)
        return self.async_create_entry(
            title="Enpal Box", data={"use_options_flow": True}, options=options
        )

    @callback
    def async_remove(self) -> None:
        """The flow ended without its last step (e.g. dialog closed).

        A newly generated key is already stored; reload so it is used.
        """
        if self._reload_on_remove:
            self.hass.config_entries.async_schedule_reload(self._reload_on_remove)
            self._reload_on_remove = None
        if self._discovery_task is not None and not self._discovery_task.done():
            self._discovery_task.cancel()

    async def async_step_user(self, user_input=None):
        """Handle the initial step - choose between manual and auto-discovery."""
        _LOGGER.info("[Enpal] Config flow started")
        
        if user_input is not None:
            if user_input.get("setup_mode") == "manual":
                return await self.async_step_manual()
            elif user_input.get("setup_mode") == "discover":
                return await self.async_step_discovery()
        
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required("setup_mode", default="discover"): list_selector(
                    ["discover", "manual"], "setup_mode"
                ),
            }),
        )

    async def async_step_discovery(self, user_input=None):
        """Search the network with a progress view.

        The scan takes up to a minute or two on a /23 network. It runs as a
        progress task: inside the request of the dialog it outlived proxies
        and the frontend, which cancelled it without any message. Home
        Assistant calls this step again once the task is done.
        """
        task = self._discovery_task
        if task is None:
            _LOGGER.info("[Enpal] Starting discovery step")
            task = self._discovery_task = self.hass.async_create_task(self._async_discover())
        if not task.done():
            return self.async_show_progress(
                step_id="discovery",
                progress_action="discovery",
                progress_task=task,
            )
        try:
            self._discovered_devices = task.result()
        except Exception:  # noqa: BLE001 - the user can still enter the address
            _LOGGER.exception("[Enpal] Discovery failed")
            self._discovered_devices = []
        return self.async_show_progress_done(next_step_id="discovery_result")

    async def _async_discover(self) -> list[str]:
        """Quick scan of common addresses, then the full scan."""
        _LOGGER.info("[Enpal] Starting quick discovery")
        found = await quick_discover_enpal_devices(self.hass)
        if not found:
            _LOGGER.info("[Enpal] Quick discovery found nothing, starting full scan")
            # Only one Enpal Box per Home Assistant: stop at the first one.
            found = await discover_enpal_devices(self.hass, stop_after_first=True)
        return found

    async def async_step_discovery_result(self, user_input=None):
        """Pick the found box or go on with manual entry."""
        if user_input is not None:
            selected_url = user_input.get("discovered_device")
            
            if selected_url in (MANUAL_CHOICE, "none"):
                # User chose manual setup from discovery results
                return await self.async_step_manual()
            
            if selected_url:
                # User selected a discovered device
                return await self.async_step_configure(user_input={"url": selected_url})
        
        # Show discovery results
        if not self._discovered_devices:
            _LOGGER.warning("[Enpal] No Enpal devices discovered")
            
            return self.async_show_form(
                step_id="discovery_result",
                data_schema=vol.Schema({
                    vol.Required("discovered_device"): list_selector(
                        [MANUAL_CHOICE], "discovered_device"
                    ),
                }),
                errors={"base": "no_devices_found"},
                description_placeholders={
                    "discovered_count": "0",
                },
            )
        
        # The found boxes show their address, "manual" is translated.
        device_options = [
            {"value": url, "label": display_address(url)} for url in self._discovered_devices
        ]
        device_options.append({"value": MANUAL_CHOICE, "label": MANUAL_CHOICE})

        return self.async_show_form(
            step_id="discovery_result",
            data_schema=vol.Schema({
                vol.Required("discovered_device"): list_selector(
                    device_options, "discovered_device"
                )
            }),
            description_placeholders={
                "discovered_count": str(len(self._discovered_devices)),
            },
        )

    async def async_step_manual(self, user_input=None):
        """Handle manual URL entry step."""
        _LOGGER.info("[Enpal] Manual setup step")
        
        if user_input is not None:
            return await self.async_step_configure(user_input)
        
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({
                vol.Required("url"): str,
            }),
        )

    async def async_step_configure(self, user_input=None):
        """Handle configuration of interval, data source and wallbox."""
        _LOGGER.info("[Enpal] Configure step")
        
        # If coming from discovery or manual, we have the URL
        if user_input is not None and "url" in user_input:
            # Validate and store URL
            url_input = user_input["url"]
            url_checked, error = sanitize_url(url_input)
            
            device_messages = enpal_api = False
            if not error:
                device_messages, enpal_api = await detect_box_interfaces(self.hass, url_checked)
            if error or not (device_messages or enpal_api):
                errors = {"url": error or "unreachable"}
                return self.async_show_form(
                    step_id="manual",
                    data_schema=vol.Schema({
                        vol.Required("url", default=url_input): str,
                    }),
                    errors=errors,
                )
            
            # Store validated URL for next step
            self._url = url_checked
            # Box without deviceMessages page: only the Enpal API can work.
            self._api_only = enpal_api and not device_messages
        
        config = {
            "url": getattr(self, "_url", DEFAULT_URL),
            "interval": DEFAULT_INTERVAL,
            # "auto" tries the Enpal API first; preselect the API itself when
            # it is the only interface the box offers.
            "data_source": DATA_SOURCE_ENPAL_API if getattr(self, "_api_only", False) else "auto",
            "influx_token": "",
            "influx_org": "enpal",
            "influx_bucket": "solar",
        }

        # Detect firmware to warn the user before they enable WebSocket mode
        # on a box that is too old (< 8.50).
        firmware_version = await get_firmware_version(self.hass, config["url"])
        firmware_warning = get_firmware_warning(self.hass, firmware_version)

        if user_input is not None and "interval" in user_input:
            # Final step - validate and create entry
            errors: dict[str, str] = {}
            
            # Resolve data_source first so we know which wallbox validation to use
            data_source = user_input.get("data_source", "auto")
            
            auto = data_source == "auto"
            if auto:
                data_source = await resolve_auto_data_source(self.hass, self._url)
                # Lets the PSK menu offer to go on without the Enpal API.
                self._api_auto_selected = data_source == DATA_SOURCE_ENPAL_API

            if data_source == "websocket" and not auto:
                base_url = box_base_url(self._url)
                if not await detect_websocket_support(self.hass, base_url):
                    _LOGGER.warning("[Enpal] WebSocket selected but not available, falling back to HTML")
                    data_source = "html"
            elif data_source == "influxdb":
                # Expert option: no fallback, validation errors are shown instead.
                error = await validate_influx_settings(self.hass, self._url, user_input)
                if error:
                    errors["data_source"] = error
            elif data_source == DATA_SOURCE_ENPAL_API:
                # The PSK steps follow; the entry is created at their end.
                await self.async_set_unique_id(self._url)
                self._abort_if_unique_id_configured()
                self._pending_options = build_entry_options(self._url, user_input, data_source)
                self._api_host = host_from_url(self._url)
                return await self.async_step_api_psk()

            if not errors:
                
                # Set unique_id based on URL to prevent duplicate entries
                await self.async_set_unique_id(self._url)
                self._abort_if_unique_id_configured()
                
                return self.async_create_entry(
                    title="Enpal Box",
                    data={"use_options_flow": True},
                    options=build_entry_options(self._url, user_input, data_source),
                )
            
            config.update(user_input)
            return self.async_show_form(
                step_id="configure",
                data_schema=get_configure_step_schema(config),
                errors=errors,
                description_placeholders={
                    "url": display_address(self._url),
                    "firmware_warning": firmware_warning,
                },
            )
        
        return self.async_show_form(
            step_id="configure",
            data_schema=get_configure_step_schema(config),
            description_placeholders={
                "url": display_address(self._url),
                "firmware_warning": firmware_warning,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return EnpalOptionsFlowHandler()


class EnpalOptionsFlowHandler(EnpalApiPskFlowMixin, config_entries.OptionsFlowWithReload):
    """Options of the entry; Home Assistant reloads it when they change."""

    def __init__(self) -> None:
        # The entry is self.config_entry, set by Home Assistant (not yet here).
        self._pending_options: dict[str, Any] = {}

    # -- Enpal API PSK ---------------------------------------------------

    async def _async_api_psk_done(self, psk_hex: str, new_key: bool):
        # Store at once: after an enrolment or renewal the old key is invalid,
        # the key must not get lost if the dialog is closed now.
        entry = self.config_entry
        # Key and pending options in one update and one reload: a closed
        # dialog never ends the flow, so the client must stop using the old
        # key now. The flow then ends with the same options, and Home
        # Assistant does not reload a second time (it reloads only when the
        # options change).
        options = self._pending_options or dict(entry.options)
        if self.hass.config_entries.async_update_entry(
            entry, data=entry_data_with_psk(dict(entry.data), psk_hex), options=options
        ):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        if new_key:
            self._api_shown_psk = psk_hex
            return await self.async_step_api_psk_show()
        return self.async_create_entry(title="", data=options)

    async def _async_api_psk_shown(self):
        return self.async_create_entry(
            title="", data=self._pending_options or dict(self.config_entry.options))

    async def _async_api_psk_fallback(self):
        """Keep going without the Enpal API; the repairs issue offers it later."""
        options = dict(self._pending_options)
        options["data_source"] = await resolve_fallback_data_source(self.hass, options["url"])
        return self.async_create_entry(title="", data=options)

    async def async_step_api_psk_renew(self, user_input=None):
        """Let the box generate a new PSK (all other clients are locked out)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get("confirm"):
                errors["confirm"] = "renew_not_confirmed"
            else:
                runtime = entry_runtime(self.config_entry)
                client = runtime.api_client if runtime is not None else None
                from .api.enpal_api_client import EnpalLocalApiClient

                if not isinstance(client, EnpalLocalApiClient) or not client.is_connected():
                    errors["base"] = "renew_needs_connection"
                else:
                    try:
                        psk_hex = await client.renew_psk()
                    except EnpalApiError as err:
                        _LOGGER.warning("[Enpal API] PSK renewal failed: %s", err)
                        errors["base"] = "renew_failed"
                    else:
                        return await self._async_api_psk_done(psk_hex, new_key=True)
        return self.async_show_form(
            step_id="api_psk_renew",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            errors=errors,
        )

    async def async_step_init(self, user_input=None):
        _LOGGER.info("[Enpal] OptionsFlow started")
        config = get_default_config(dict(self.config_entry.options))
        errors: dict[str, str] = {}

        has_psk = bool(self.config_entry.data.get(CONF_PSK))

        if user_input:
            _LOGGER.debug("[Enpal] OptionsFlow input: %s", redact_options(user_input))
            result, errors = await process_user_input(
                self.hass, user_input, stored=dict(self.config_entry.options))
            if result:
                if result.get("data_source") == DATA_SOURCE_ENPAL_API:
                    action = user_input.get("api_psk_action", "keep")
                    self._pending_options = result
                    self._api_host = host_from_url(result["url"])
                    self._api_auto_selected = user_input.get("data_source") == "auto"
                    if action == "renew" and has_psk:
                        return await self.async_step_api_psk_renew()
                    if action == "setup" or not has_psk:
                        return await self.async_step_api_psk()
                return self.async_create_entry(title="", data=result)
            config.update(user_input)

        # Wallbox source selection (firmware 8.50+), shown when the box
        # reports wallbox sensors.
        wallbox_sources = await get_wallbox_source_options(
            self.hass, config["url"], self.config_entry.entry_id
        )

        # Detect firmware to warn before enabling WebSocket mode on old boxes.
        firmware_version = await get_firmware_version(self.hass, config["url"])
        firmware_warning = get_firmware_warning(self.hass, firmware_version)

        return self.async_show_form(
            step_id="init",
            data_schema=get_form_schema(
                config,
                wallbox_sources,
                offer_psk_actions=(
                    has_psk
                    and self.config_entry.options.get("data_source") == DATA_SOURCE_ENPAL_API
                ),
            ),
            errors=errors,
            description_placeholders={
                "firmware_warning": firmware_warning,
            },
        )

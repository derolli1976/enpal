#
# Home Assistant Custom Component: Enpal Webparser
#
# File: enpal_api_flow.py
#
# Description:
#   PSK setup steps for the Enpal API data source, shared by the config flow,
#   the options flow and the reauth flow:
#     api_psk                 menu: new key from the box or existing key
#     api_psk_enrol           how to open the setup window on the box; its OK
#                             waits for the box (progress view)
#     api_psk_enrol_retry     the window check again, with the wait's error
#     api_psk_enrol_confirm   remaining window time, then request the key
#     api_psk_manual          enter an existing key (e.g. from evcc)
#     api_psk_show            show a new key once (options/reauth)
#     api_psk_fallback        go on without the Enpal API (only after "auto")
#   The flow that mixes this in implements ``_async_api_psk_done`` (and
#   ``_async_api_psk_fallback`` if it sets ``_api_auto_selected``).
#
#   The PSK is never logged.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

import asyncio
import logging
from typing import Any, Dict, Optional

import voluptuous as vol

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api.enpal_api_client import (
    ApiNotSupported,
    CannotConnect,
    EnpalApiError,
    EnrolmentClosed,
    PskAuthFailed,
    PskNotConfigured,
    SessionLimitReached,
    enrol,
    open_session,
    parse_psk,
    psk_status,
)
from .const import CONF_PSK, DOMAIN

_LOGGER = logging.getLogger(__name__)

FIELD_PSK = "api_psk"

# Window check after the user's OK (seconds): how long to wait for a box that
# is still starting up, how long for the window once the box answers, and
# the poll interval and timeout of each status request.
ENROL_WAIT_UNREACHABLE = 90
ENROL_WAIT_OPEN = 20
ENROL_POLL_INTERVAL = 3
ENROL_POLL_TIMEOUT = 5


def format_remaining(seconds: int) -> str:
    minutes, secs = divmod(max(0, int(seconds)), 60)
    return f"{minutes}:{secs:02d}"


def error_key(err: Exception) -> str:
    """Translation key of the form error for an Enpal API error."""
    if isinstance(err, ApiNotSupported):
        return "api_not_supported"
    if isinstance(err, PskNotConfigured):
        return "psk_not_configured"
    if isinstance(err, PskAuthFailed):
        return "psk_auth_failed"
    if isinstance(err, EnrolmentClosed):
        return "enrol_window_closed"
    if isinstance(err, SessionLimitReached):
        return "session_limit"
    if isinstance(err, CannotConnect):
        return "cannot_connect"
    return "api_protocol_error"


async def async_test_psk(hass, host: str, psk: bytes) -> None:
    """Open one session with the key and close it again (raises on failure)."""
    channel = await open_session(async_get_clientsession(hass), host, psk, timeout=10,
                                 heartbeat=None)
    await channel.close()


class EnpalApiPskFlowMixin:
    """PSK steps for flows that know the box host (``self._api_host``)."""

    _api_host: Optional[str] = None
    _api_window: int = 0
    _api_shown_psk: Optional[str] = None
    _api_auto_selected: bool = False
    _api_wait_task: Optional["asyncio.Task[Optional[str]]"] = None
    _api_wait_error: Optional[str] = None

    async def _async_api_psk_done(self, psk_hex: str, new_key: bool):
        """Store the key and finish the flow (implemented by the flow)."""
        raise NotImplementedError

    async def _async_api_psk_shown(self):
        """Finish after the new key has been shown (options/reauth)."""
        raise NotImplementedError

    async def _async_api_psk_fallback(self):
        """Continue without the Enpal API (only offered after "auto")."""
        raise NotImplementedError

    async def async_step_api_psk(self, user_input=None):
        menu = ["api_psk_enrol", "api_psk_manual"]
        if self._api_auto_selected:
            # "auto" chose the Enpal API; without a key at hand the user can
            # go on with the previous data sources and switch later.
            menu.append("api_psk_fallback")
        return self.async_show_menu(
            step_id="api_psk",
            menu_options=menu,
            description_placeholders={"host": self._api_host or ""},
        )

    async def async_step_api_psk_fallback(self, user_input=None):
        return await self._async_api_psk_fallback()

    async def async_step_api_psk_enrol(self, user_input: Optional[Dict[str, Any]] = None):
        """Window check: instructions, then wait for the box with a progress view.

        The OK starts the wait as a progress task; Home Assistant calls this
        step again (without input) once the task is done.
        """
        task = self._api_wait_task
        if task is None:
            if user_input is None:
                return self._api_psk_enrol_form({})
            task = self._api_wait_task = self.hass.async_create_task(
                self._async_wait_for_enrol_window()
            )
        if not task.done():
            return self.async_show_progress(
                step_id="api_psk_enrol",
                progress_action="api_psk_wait",
                progress_task=task,
                description_placeholders={"host": self._api_host or ""},
            )
        self._api_wait_task = None
        try:
            error = task.result()
        except Exception:  # noqa: BLE001 - shown as a form error, details in the log
            _LOGGER.exception("[Enpal API] Window check failed")
            error = "api_protocol_error"
        if error is None:
            return self.async_show_progress_done(next_step_id="api_psk_enrol_confirm")
        self._api_wait_error = error
        return self.async_show_progress_done(next_step_id="api_psk_enrol_retry")

    async def async_step_api_psk_enrol_retry(self, user_input: Optional[Dict[str, Any]] = None):
        """Show the window check again with the error of the last wait."""
        error, self._api_wait_error = self._api_wait_error, None
        return self._api_psk_enrol_form({"base": error} if error else {})

    async def _async_wait_for_enrol_window(self) -> Optional[str]:
        """Poll the PSK status until the setup window is open.

        Right after power-on the box answers ping long before its web server
        and API are up, so the user's OK often comes too early. Instead of
        failing at once, keep asking while the box is unreachable (up to
        ENROL_WAIT_UNREACHABLE) and, once it answers, give the window a short
        time to open (ENROL_WAIT_OPEN). Returns None with ``_api_window`` set
        when the window is open, otherwise the error key of the last answer.
        """
        session = async_get_clientsession(self.hass)
        loop = asyncio.get_running_loop()
        start = loop.time()
        first_answer: Optional[float] = None
        while True:
            try:
                status = await psk_status(session, self._api_host,
                                          timeout=ENROL_POLL_TIMEOUT)
            except CannotConnect as err:
                error, reachable = error_key(err), False
                _LOGGER.debug("[Enpal API] Box not reachable yet: %s", err)
            except EnpalApiError as err:
                # The web server may answer before the API is ready.
                error, reachable = error_key(err), True
                _LOGGER.debug("[Enpal API] PSK status not ready yet: %s", err)
            else:
                self._api_window = status.enrolment_for
                if self._api_window > 0:
                    return None
                error, reachable = "enrol_window_closed", True
            now = loop.time()
            if reachable and first_answer is None:
                first_answer = now
            deadline = start + ENROL_WAIT_UNREACHABLE
            if first_answer is not None:
                deadline = min(deadline, first_answer + ENROL_WAIT_OPEN)
            if now + ENROL_POLL_INTERVAL >= deadline:
                _LOGGER.info("[Enpal API] Setup window not available after %.0f s: %s",
                             now - start, error)
                return error
            await asyncio.sleep(ENROL_POLL_INTERVAL)

    def _api_psk_enrol_form(self, errors: Dict[str, str]):
        """Form of the window check (its OK checks the setup window again)."""
        return self.async_show_form(
            step_id="api_psk_enrol",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"host": self._api_host or ""},
        )

    async def async_step_api_psk_enrol_confirm(self, user_input: Optional[Dict[str, Any]] = None):
        errors: Dict[str, str] = {}
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            try:
                psk = await enrol(session, self._api_host)
            except EnpalApiError as err:
                _LOGGER.warning("[Enpal API] Enrolment failed: %s", err)
                errors["base"] = error_key(err)
            else:
                _LOGGER.info("[Enpal API] New PSK received from %s", self._api_host)
                try:
                    await async_test_psk(self.hass, self._api_host, psk)
                except EnpalApiError as err:
                    # The box has a new key now; keep it anyway, but tell why
                    # the first session did not work.
                    _LOGGER.warning("[Enpal API] Test session with the new PSK failed: %s", err)
                return await self._async_api_psk_done(psk.hex(), new_key=True)
            # Refresh the remaining time for the form.
            try:
                self._api_window = (await psk_status(session, self._api_host)).enrolment_for
            except EnpalApiError as err:
                # The box is not reachable (e.g. still starting up), so the
                # remaining time is unknown. Back to the window check: its OK
                # checks the window again, like starting over, instead of
                # showing 0:00 here.
                _LOGGER.info("[Enpal API] PSK status check failed: %s", err)
                return self._api_psk_enrol_form(errors)
        return self.async_show_form(
            step_id="api_psk_enrol_confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"remaining": format_remaining(self._api_window)},
        )

    async def async_step_api_psk_manual(self, user_input: Optional[Dict[str, Any]] = None):
        errors: Dict[str, str] = {}
        if user_input is not None:
            try:
                psk = parse_psk(user_input.get(FIELD_PSK, ""))
            except ValueError:
                errors[FIELD_PSK] = "invalid_psk_format"
            else:
                try:
                    await async_test_psk(self.hass, self._api_host, psk)
                except EnpalApiError as err:
                    _LOGGER.info("[Enpal API] Entered PSK could not be verified: %s",
                                 type(err).__name__)
                    errors["base"] = error_key(err)
                else:
                    return await self._async_api_psk_done(psk.hex(), new_key=False)
        return self.async_show_form(
            step_id="api_psk_manual",
            data_schema=vol.Schema({vol.Required(FIELD_PSK): str}),
            errors=errors,
            description_placeholders={"host": self._api_host or ""},
        )

    async def async_step_api_psk_show(self, user_input: Optional[Dict[str, Any]] = None):
        if user_input is not None:
            self._api_shown_psk = None
            return await self._async_api_psk_shown()
        return self.async_show_form(
            step_id="api_psk_show",
            data_schema=vol.Schema({}),
            description_placeholders={"psk": self._api_shown_psk or ""},
        )


def entry_data_with_psk(data: Dict[str, Any], psk_hex: str) -> Dict[str, Any]:
    return {**data, CONF_PSK: psk_hex}


_SKIP_RELOAD = "skip_reload_entry_ids"


def skip_next_reload(hass, entry_id: str) -> None:
    """Let the update listener skip the reload of the next entry update."""
    hass.data.setdefault(DOMAIN, {}).setdefault(_SKIP_RELOAD, set()).add(entry_id)


def consume_skip_reload(hass, entry_id: str) -> bool:
    """Whether a reload was to be skipped (the mark is removed)."""
    marks = hass.data.get(DOMAIN, {}).get(_SKIP_RELOAD)
    if marks and entry_id in marks:
        marks.discard(entry_id)
        return True
    return False

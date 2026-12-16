# Enpal Solar Integration - AI Coding Agent Instructions

## Project Overview
This is a Home Assistant custom integration that reads data from local Enpal solar systems and creates sensors dynamically. It supports several data sources and optional wallbox control.

**Target**: First-generation Enpal boxes that expose a local web interface (NOT all Enpal systems are supported). Enpal boxes get their IP address via DHCP from the router.

**Data-source modes** (chosen in the config flow, stored as `data_source` = `auto` / `enpal_api` / `websocket` / `influxdb` / `html`; `auto` tries the Enpal API first, then WebSocket, then HTML):
- **Enpal API mode (official, 3.4.0+)**: Enpal's official local interface, developed in coordination with Enpal. The UI keeps the label "(offiziell, Beta)" on purpose. Noise-encrypted WebSocket session with a PSK (`noiseprotocol==0.3.1`) and a push value stream. Key pieces:
  - `api/enpal_api_client.py` (`EnpalLocalApiClient`) and `api/enpal_api_session.py`: `RateLimiter` for the box limit of 4 messages/s; max 8 sessions incl. one-shot requests → `SessionLimitReached`; explicit PSK rejection → `PskAuthFailed`/reauth; `HandshakeDropped` heuristic only for first-draft firmware; plain-HTTP PSK status endpoint via `psk_status`/`enrol`
  - `api/enpal_api_mapping.py`: API values → the same entity ids, units and device classes as WebSocket mode on firmware 8.51 (battery lifetime counters and EEBUS as on 8.53: `OFFICIAL_KEY_GROUPS` in `const.py`, used by the Enpal API and InfluxDB only; the WebSocket client keeps `SENSOR_KEY_GROUPS`, its 8.51/8.52 rows carry no card). Missing or unsupported values become `unavailable`, never 0. The client holds a missing value for `MISSING_GRACE` (120 s), state readings without a unit for `STATE_MISSING_GRACE` (120 min; the box reads some only every ~500 s and reports them missing for up to 70 min) and calculates `Energy.Consumption.Total.Lifetime` from the production/grid/battery lifetime counters when the box reports it unsupported, never letting it go down; once reported unsupported, occasional `available` box values are ignored (they froze on 8.53)
  - `enpal_api_flow.py`: PSK steps shared by config, options and reauth flow (enrol after power-cycling the box within the setup window, or manual key; the key is shown once and never logged; "continue without Enpal API" fallback after auto-detect)
  - `enpal_api_offer.py`: repairs issues `enpal_api_available_<entry>` on other data sources and `legacy_wallbox_addon_<entry>` while the old add-on still answers; checked at setup and every 6 h
  - `enpal_api_keys.py`: logs added/removed value keys between starts
  - Discovery falls back to the PSK status endpoint for boxes without web UI
- **HTML mode (Legacy)**: Periodically scrapes `http://<enpal-box-ip>/deviceMessages` and parses the HTML tables.
- **WebSocket mode (Firmware 8.50+)**: Connects to the box's Blazor SignalR WebSocket for real-time data and native wallbox control.
- **InfluxDB mode (Expert, 3.2.0+)**: Polls the box's local InfluxDB 2.x (port 8086, bucket `solar`, org `enpal`; token from Enpal support via the app chatbot). `api/influx_client.py` runs one Flux `last()` query per poll and maps the rows through the same alias/group/unit pipeline, producing identical entity ids. Numeric values only (no wallbox status/mode strings, no serials); wallbox control/status stays on the Blazor client. Never chosen by auto-detect.

**Firmware dependency**: The WebSocket mode, native wallbox control, and the incremental RenderBatch parsing require Enpal firmware **Solar Rel. 8.50** or later (tested with `8.50.1` and `8.51.0` on Huawei and FoxESS systems). On 8.51 the HTTP page only pre-renders "Site Data"; all device rows arrive via WebSocket RenderBatches, and some rows are hidden behind per-card checkboxes the client enables itself. Older firmware keeps working in HTML mode only.

## Architecture & Key Components

### Data Flow
1. **HTML Scraping** (`utils.py`): Fetches HTML from Enpal box → BeautifulSoup parsing → extracts sensor data from `<div class="card">` elements
2. **WebSocket / RenderBatch** (`api/websocket_client.py`, `api/render_batch.py`): Blazor SignalR push → incremental binary RenderBatch diff → patches a cached sensor baseline in real time
3. **Dynamic Entity Creation** (`sensor.py`, `entity_factory.py`): Parsed data → DataUpdateCoordinator → Auto-generated HA sensor entities (created at runtime as new keys appear, values retained when keys disappear)
4. **Wallbox Control** (`button.py`, `switch.py`, `select.py` + `wallbox_api.py`): Blazor clicks on the `/wallbox` page of the box (firmware 8.50+) in WebSocket, HTML and InfluxDB mode, requests over the Enpal API in Enpal API mode. The legacy add-on (port 36725) is no longer used since 3.4.0b6; `enpal_api_offer.py` only asks whether it still runs, to suggest uninstalling it

### Critical Files
- **`utils.py`**: Core parsing logic (`parse_enpal_html_sensors`, `expand_inverter_system_state`). All sensor extraction happens here.
- **`const.py`**: All constants including unit mappings, device class overrides, icon mappings
- **`entity_factory.py`**: Factory pattern for creating sensor entities with proper device_class/state_class assignments
- **`sensor.py`**: Sensor platform: entities from the coordinator data (added dynamically), wallbox status sensors, the calculated DC total/daily energy sensors
- **`coordinator.py`**: `create_data_client` (client per data source; the Enpal API client is started in `__init__.py`), `async_prepare_coordinator` (coordinator with the bounded fallback, push handling, first refresh) and the HTML-mode repairs issue
- **`api/enpal_api_session.py`**: session layer of the Enpal API (errors, PSK status/enrolment endpoints, rate limiter, Noise channel, handshake); `api/enpal_api_client.py` keeps the client and re-exports these names
- **Config entry version 1.3**: `async_migrate_entry` in `__init__.py` brings older entries there once (drops `groups`, `excluded_groups`, `timeout`, `use_wallbox`, `use_wallbox_addon`; old `data_source` default)
- **`config_flow.py`**: Multi-step UI configuration with auto-discovery and manual setup options, URL validation (a bare IP gets `http://`), data source selection
- **`discovery.py`**: Network scanning utilities for auto-discovering Enpal boxes on local subnets (subnets from Home Assistant's `network.async_get_adapters`)
- **`runtime.py`**: `EnpalRuntimeData` in `entry.runtime_data` (clients, coordinators, main device id). Read it with `entry_runtime(entry)` outside setup/unload; Home Assistant removes it on unload. The integration keeps nothing in `hass.data`
- **`repairs.py`**: HA repair flow. Surfaces a fixable issue when the box reports a wallbox but no wallbox status source could be auto-detected; the flow lets the user pick the raw sensor and writes it to the `wallbox_status_source` option (see below)
- **`wallbox_api.py`**: Centralized API client for all wallbox communication. `WallboxApiClient` clicks the buttons of the Blazor `/wallbox` page and raises `HomeAssistantError` when the page is unreachable or a click fails; `EnpalApiWallboxClient` controls the wallbox over the Enpal API
- **`api/websocket_client.py`**: Blazor SignalR client. Connect/handshake, ping loop, message read loop. Handles `JS.RenderBatch` pushes incrementally (see below) and exposes `_scrape_and_parse()` as the full-scrape baseline source
- **`api/render_batch.py`**: Decodes the Blazor RenderBatch binary payload (`parse_render_batch_strings`, `extract_changed_rows`, `is_patchable_value`). Pure functions, defensive: returns `[]` on malformed/empty frames
- **`api/wallbox_client.py`**, **`api/html_client.py`**, **`api/protocol.py`**, **`api/base.py`**: Blazor button clicks, HTTP client, SignalR/MessagePack protocol helpers, shared base

### WebSocket Incremental RenderBatch Parsing (Firmware 8.50)
In WebSocket mode the box pushes a binary Blazor RenderBatch on every change (~every 5 s). Instead of re-scraping the full page each time, `websocket_client._on_render_batch` patches a cached baseline incrementally.

- **Binary layout** (see `render_batch.py` docstring): last 4 bytes = int32 LE string-table offset; the table is an array of int32 offsets to VLQ-length-prefixed UTF-8 strings.
- **Row pattern** per changed sensor (DOM order): `'dp-flash', '<DottedKey>', '<ws>', '<value>'[, '<unit>'], '<ws>', '<timestamp>'`. A linear scan is enough; no virtual-DOM reconstruction.
- **Fast path** (`_apply_diff`): only patches unambiguous keys (`_key_index[make_id(key)]` has exactly 1 index). Reuses `get_class_and_unit` + `normalize_value_and_unit` so values match the HTML parser (e.g. Wh→kWh).
- **Slow path / safety net**: the coordinator's existing periodic full scrape (`fetch_data()` → `_set_baseline`, default 60 s) refreshes the baseline and corrects ambiguous/new/oversized rows.
- **Deliberately skipped on the fast path** (handled by the full scrape): ~10 ambiguous keys whose dotted name appears in two groups (e.g. `power_ac_phase_a/b/c`, `voltage_phase_a/b/c` in Inverter+PowerSensor; `power_battery_charge_discharge` etc. in Inverter+Battery), empty values, and values >200 chars (inverter system state).
- **Worst case** degrades gracefully to plain interval polling (= current HTML behavior).
- **Bounds against malformed frames**: `parse_render_batch_strings` decodes the strings in place, a length (VLQ) has at most 5 bytes, and a table that decodes more than twice the batch size counts as malformed (`[]`). `protocol.decode_messages` keeps the messages before a broken one instead of raising. WebSocket limits: `max_msg_size` 65535 for the Enpal API (one Noise message), `BLAZOR_MAX_MESSAGE` (4 MiB, aiohttp's default) for the Blazor clients.

### Special Parsing Logic: Inverter System State
The inverter "System State" sensor contains a 200+ character bitfield string like `"State Decimal: 1234 Bits: 0101010101..."`.

**Problem**: String too long (>255 chars) for HA sensor states  
**Solution**: `expand_inverter_system_state()` in `utils.py` splits it into multiple short sensors:
- `sensor.inverter_system_state_decimal` (numeric value)
- `sensor.inverter_system_state_flags` (comma-separated active flags)
- Individual binary state sensors for each bit (e.g., `sensor.inverter_system_state_standby`)

**Detection**: Uses regex `INV_STATE_RE` OR length check `len(value_raw) > 200 and "Bits" in value_raw`

## Development Workflows

### Running Tests
```powershell
# Set PYTHONPATH to project root (critical for imports)
$env:PYTHONPATH = "e:\Github\enpal"

# Run all tests
pytest

# Run specific test file
pytest custom_components/enpal_webparser/tests/test_utils.py

# Run with verbose output
pytest -v
```

CI workflows pin every action to a commit SHA with the version in a comment (`uses: actions/checkout@<sha> # v7.0.1`); change both together. Dependabot (`.github/dependabot.yml`) proposes the updates weekly as one pull request into `dev`; GitHub reads that file from `main`, so it starts with the next release. Workflows get read access only, unless a job needs more.

Tests need Python 3.14 and Home Assistant 2026.10: `requirements.txt` pins `homeassistant==2026.10.0`, the minimum in `hacs.json` (HACS does not offer the integration to older versions).

**Test Structure**:
- `conftest.py`: Fixtures like `real_html` (loads `fixtures/deviceMessages.html`)
- Tests use real HTML fixtures to validate parsing against actual Enpal output
- No mocking of BeautifulSoup - tests parse actual HTML structure

### Adding New Sensors
1. **If sensor appears in HTML but not in HA**: Every card is parsed (there is no group selection since 3.4.0b6); check the debug line `Parsed cards: ...` and whether the entity or its device is disabled in HA
2. **Custom unit/device_class**: Add to `DEVICE_CLASS_OVERRIDES` or `STATE_CLASS_OVERRIDES` in `const.py`
3. **Custom icon**: Add mapping to `ICON_MAP` using sensor's `unique_id` format (e.g., `"iotedgedevice_cpu_load": "mdi:cpu-64-bit"`)

### Debugging Sensor Issues
- Check logs with prefix `[Enpal]` - all modules use this
- Sensor unique_ids generated via `make_id()`: lowercase, non-alphanumeric → `_`
- Friendly names created via `friendly_name(group, sensor_name)` - handles special formatting like unit letters in parentheses

## Project-Specific Conventions

### Wallbox API Communication Pattern
All wallbox API calls use the centralized `WallboxApiClient` class (`wallbox_api.py`):
```python
from .wallbox_api import WallboxApiClient

api_client = WallboxApiClient(hass, enpal_base_url="http://<enpal-box-ip>")
await api_client.start_charging()  # True, or raises HomeAssistantError
data = await api_client.get_status()  # Returns dict or None

# For actions that need sensor refresh:
await api_client.call_and_refresh_sensors(
    "/start",
    sensor_entities=["sensor.wallbox_status"]
)
```

**Key benefits**: Centralized error handling, logging, timeout management, and sensor refresh logic.

### Logging Pattern
```python
_LOGGER.info("[Enpal] Your message: %s", variable)  # Always prefix with [Enpal]
```

### Entity Naming
- **Unique ID**: `make_id("Inverter Power DC Total")` → `"inverter_power_dc_total"`
- **Friendly Name**: `friendly_name("Inverter", "Power.DC.L1")` → `"Inverter: Power DC (L1)"`

### Coordinator Pattern
- Sensors use `DataUpdateCoordinator` with a bounded fallback (`last_known_data.py`): a failed update returns the last known values for at most `MAX_STALE_INTERVALS` (3) update intervals after they arrived by poll or push, as copies flagged `stale=True` so the DC energy counter and the counter jump guard ignore them. After that the update raises `UpdateFailed` and the entities become unavailable instead of freezing. An update without any sensor values counts as failed. The wallbox status coordinator uses the same fallback
- Both coordinators get `config_entry=entry` explicitly (not through Home Assistant's ContextVar)
- Wallbox has a separate coordinator that polls the wallbox client (`/wallbox` page or Enpal API); it only runs when `/deviceMessages` does not carry the wallbox mode/status

### Platform Loading
- Always `["sensor", "button", "switch", "select"]`; there is no wallbox option (removed in 4.0.0, config entry 1.3)
- The wallbox entities appear once the box delivers values of the Wallbox group (`wallbox_present`): the sensor platform adds the mode/status sensors, sets `runtime.wallbox_ready` and sends `wallbox_signal(entry_id)`; button, switch and select wait for it with `async_on_wallbox`. On 8.51 the wallbox rows arrive by push after the setup, so this happens in the coordinator listener too
- Control needs the Enpal API or the `/wallbox` page (firmware 8.50+; WebSocket mode implies it, HTML and InfluxDB ask the box). Without it `runtime.wallbox_client` stays `None` and no controls are created

## Integration Points

### External Dependencies
- **BeautifulSoup** (`bs4`): HTML parsing - assumes specific structure with `<div class="card"><h2>GroupName</h2><table><tr><td>Sensor</td><td>Value</td><td>Timestamp</td></tr>`
- **Wallbox Add-on (removed in 3.4.0b6)**: The separate add-on (HTTP API on port 36725) is no longer used with any data source. A repairs issue (`legacy_wallbox_addon`) asks to uninstall it while it still answers

### Home Assistant Integration
- **Config Flow**: Multi-step UI-only configuration (no YAML)
  - Step 1: Choose between auto-discovery and manual setup
  - Step 2 (discovery): Scan local network subnets for Enpal boxes as a progress task (`async_show_progress`; the full scan stops at the first box), then `discovery_result` presents found devices
  - Step 2 (manual): Enter URL manually
  - Step 3: Configure interval and data source
- **Network Discovery**: Takes the 192.168.x.x networks of Home Assistant's network adapters, scans the hosts for the box (start page, `/deviceMessages`, PSK status endpoint), max 1024 hosts safety limit
- **Restore State**: `DailyResetFromEntitySensor` uses `RestoreEntity` to persist daily energy totals across HA restarts
- **Devices instead of group selection**: Inverter, battery, wallbox, heat pump and power sensor are sub-devices of the Enpal Box (`devices.py`). Users disable values they do not need per device or entity in HA; the integration has no group selection (removed in 3.4.0b6, the old `groups`/`excluded_groups` options are ignored)
- **Entity names and ids (3.4.0b11)**: All entities set `has_entity_name` (`EnpalDeviceEntity`), so Home Assistant puts the device name in front. Sensors on a sub-device drop the group prefix (`_entity_name` in `entity_factory.py`); groups on the Enpal Box (Site Data, IoTEdgeDevice) keep it. Fixed entities (wallbox switch, select, buttons, mode/status sensors, DC total/daily) use `translation_key`, names in `translations/*.json` under `entity`. Every entity suggests its entity id from before 4.0.0 (`legacy_entity_id` in `devices.py`, literal ids for the fixed entities), so new installations get the documented ids. Do not change these ids: README, automations and the Energy dashboard use them. The one decided exception (3.4.0b14): Enpal API and InfluxDB give the battery lifetime counters and EEBUS values the 8.53 groups (`energy_battery_*_lifetime`, `iotedgedevice_eebus_*`); the repair "Enpal API verfügbar" lists affected entities before the switch Select options and sensor states are not translated, automations compare them
- **Reloads**: the entry has no update listener. The options flow is an `OptionsFlowWithReload` (Home Assistant reloads when it ends with changed options) and takes the entry from `self.config_entry`. Flows that change the entry otherwise call `async_schedule_reload` themselves: the options flow after storing a renewed PSK, the reauth flow once at its end, the repair flows after their update. Never add an update listener: Home Assistant raises an error when an `OptionsFlowWithReload` ends while the entry has one
- **One Enpal Box**: `"single_config_entry": true` in the manifest. Unique ids and device identifiers are not per entry, a second entry would collide

## Common Pitfalls

1. **255 Character Limit**: HA sensors have state string length limits. Always truncate long values or split them (see inverter system state)
2. **Timestamp Parsing**: Use `ENPAL_TIMESTAMP_FORMAT = "%m/%d/%Y %H:%M:%S"` - Enpal uses MM/DD/YYYY format
3. **Unit Conversion**: Wh → kWh conversion happens in `normalize_value_and_unit()` to match HA energy dashboard expectations
4. **Wallbox Status Dependency**: Switch/select entities listen to `sensor.wallbox_status` state changes - ensure sensor exists before enabling controls
5. **Wallbox status source naming varies by firmware**: The raw status sensor can be `Status.Wallbox.Connector.1` (→ `status_wallbox_connector_1`) or `Status.Connector.1` (→ `wallbox_status_connector_1`, e.g. Enpal ArC GEN2). Both are in `WALLBOX_STATUS_SOURCE_CANDIDATES` (`const.py`). `Status.Wallbox.Connected` (1/0 attach flag) is intentionally NOT a candidate. If auto-detect fails, `sensor.py` `_manage_wallbox_status_issue()` raises a repair issue and `repairs.py` lets the user pick the source. `get_wallbox_source_options` lists the wallbox sensors of a loaded entry from its own data (Enpal API client or coordinator; the 8.51 HTTP page has no wallbox rows) and always offers the stored sources too, so saving the options never resets a picked source to "auto".
6. **Inverter state bitfield differs by vendor**: Huawei ships the bitfield under `Inverter.System.State`, Sungrow under `Inverter.Running.State` (with its own bit labels), and the other key is a short plain value. Detect the bitfield by its value (`_is_system_state_value`), never by a hardcoded key. Bit labels come from the blob (`parse_inverter_state_bits`); `_HISTORIC_BIT_LABELS` keeps the existing Huawei entity ids stable, `INV_BITS` is only the fallback for label-less blobs.
7. **Blazor event payloads**: Checkbox clicks via `DispatchEventAsync` take exactly `{"value": true}`. `ChangeEventArgs` rejects unknown members such as `"type"`, which broke the hidden-row checkboxes before 3.1.0. `MouseEventArgs` for the wallbox buttons does have a `type` property.

## Release Process
These steps are identical for every release (beta and final):

1. **Manifest**: Set the version in `custom_components/enpal_webparser/manifest.json` (beta: `X.Y.Zb<n>`, final: `X.Y.Z`).
2. **Release Notes**: Create `docs/RELEASE_NOTES_<version>.md`. For a final release, consolidate the beta release notes into one document and remove beta-specific hints. Style: German, "du"-address, see "Documentation Writing Style" below. Standard sections: Was ist neu / Fixes, Getestet, Kompatibilität, Unterstützung (sponsoring block).
3. **README**: The README describes only the current feature set for end users, short and without technical detail. No version history and no "Neu in Version X" sections; changes belong in the release notes. Update the README only if a user-visible feature changes. Check the firmware badge (`tested with enpal firmware`) and update if needed.
4. **Copilot instructions**: Update the "Branch Context" section in this file (current version, link to the release notes). Keep it short; the details go into the release notes.
5. **Tests**: Run `pytest` with `PYTHONPATH` set to the project root. All tests must pass.
6. **Pull Request**: PR from `dev` to `main` with the template from `.github/pull_request_template.md` filled in.
7. **GitHub Release**: After the merge, create a release with tag `v<version>` on `main`. Use the release notes content as the description. Mark beta releases as "Pre-release". HACS reads the version from the manifest.

## Branch Context
Keep this section short: current state and links. Details of each version belong in the release notes, not here.

- **Current**: release prep on `dev`, test beta **3.9.9b3** (the only pre-release since 3.3.0 still online). Minimum Home Assistant 2026.10.0. The final release becomes **4.0.0**, a major version because the sensor group selection and the wallbox add-on were removed. Working PRs into `dev` keep the current version; only a beta that gets published bumps it (`3.9.9bN`). Release notes of the beta: [docs/RELEASE_NOTES_3.9.9b3.md](../docs/RELEASE_NOTES_3.9.9b3.md).
- **Release PR**: draft PR #205 dev → main "Release 4.0.0 - Enpal API und Code-Review", milestone v4.0.0. Release notes: [docs/RELEASE_NOTES_4.0.0.md](../docs/RELEASE_NOTES_4.0.0.md), README on the state of 4.0.0. Tracking issue #199 stays open until Enpal rolls the firmware out more widely.
- **Tests**: end-to-end test on the real box done with 3.9.9b2; the last change (IPv6 address check, #222) was tested manually. The user merges #205 once Enpal has rolled out the Enpal API; afterwards a separate release branch from `main` sets the manifest to `4.0.0` and updates this section. The Enpal API keeps its "(Beta)" label in 4.0.0; review the wording once Enpal publishes the API description on GitHub.
- **Earlier releases**: see `docs/RELEASE_NOTES_*.md` (3.3.0 sub-devices, 3.2.0 InfluxDB data source and Sungrow system state, 3.1.x firmware 8.51 support).
- **Scripts**: `scripts/enpal_api_cli.py` tries the Enpal API against a real box (status, enrol, capture, wallbox); `scripts/fixtures_to_enpal_api.py` generates the Enpal API test fixtures from the HTML fixtures and `tests/websocket.json`. The WebSocket sniffer, the InfluxDB analysis scripts, the deploy script and the release notes of deleted pre-releases were removed before 4.0.0; they are in the git history.
- **Release notes**: `docs/` keeps the notes of final releases and of pre-releases that are still online on GitHub.

## Documentation Writing Style (README, Release Notes, German user-facing docs)
User-facing docs are written in German. Avoid AI-typical phrasing and "AI slop". Target style: short, concrete declarative sentences.

**Avoid:**
- Tricolons / "nicht nur X, sondern auch Y und Z" and other symmetric/parallel sentence patterns
- Filler and escalation phrases: "Genau hier/dort beginnt", "Damit wird deutlich", "Die eigentliche Frage", "entscheidend ist", "Mehrwert schaffen", "Potenziale heben", "in einer zunehmend komplexen Welt", "in der heutigen schnelllebigen Welt", "es ist wichtig zu beachten", "jetzt wird es richtig spannend"
- Stacked transitions like repeated "zudem / darüber hinaus"
- Em-dashes and en-dashes (—/–); use a period, comma, or restructure the sentence instead
- Inflated marketing words ("deutlich", "unbedingt", "ganz ohne") and "Vorteile auf einen Blick"-style headers

**Prefer:** plain statements of what changed and why, one idea per sentence, consistent "du"-address in instructions.

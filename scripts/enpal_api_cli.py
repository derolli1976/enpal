"""Command line tool to try the Enpal API against a real Enpal Box.

Meant for the developer build of the box firmware: collect real data before
and while the integration is tested. Run it from the repository root with
the development environment (it reuses the integration's client):

    python scripts/enpal_api_cli.py status   192.168.1.50
    python scripts/enpal_api_cli.py enrol    192.168.1.50 --psk-file .local/psk.txt
    python scripts/enpal_api_cli.py keys     192.168.1.50
    python scripts/enpal_api_cli.py get      192.168.1.50 Power.DC.Total Inverter.Running.State
    python scripts/enpal_api_cli.py capture  192.168.1.50 --seconds 300 --out .local/stream.jsonl
    python scripts/enpal_api_cli.py compare  192.168.1.50
    python scripts/enpal_api_cli.py wallbox  192.168.1.50 [eco|fast|solar|smart|start|stop]

The PSK is read from the environment variable ENPAL_API_PSK or from the file
given with --psk-file. It is never printed, except by "enrol", which has to
hand the new key to you; with --psk-file it is written to that file instead.
Captured data may contain serial numbers: keep it under .local/ (ignored by
git) and sanitize it before sharing.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from custom_components.enpal_webparser.api.enpal_api_client import (  # noqa: E402
    CHARGE_MODES,
    EnpalApiError,
    EnpalLocalApiClient,
    enrol,
    host_from_url,
    open_session,
    parse_psk,
    psk_status,
)
from custom_components.enpal_webparser.api.enpal_api_mapping import (  # noqa: E402
    api_value_to_sensors,
    build_sensor_list,
)

PSK_ENV = "ENPAL_API_PSK"


def _load_psk(args) -> bytes:
    text = os.environ.get(PSK_ENV)
    if args.psk_file:
        text = Path(args.psk_file).read_text(encoding="utf-8")
    if not text:
        raise SystemExit(f"No PSK: set {PSK_ENV} or pass --psk-file")
    try:
        return parse_psk(text)
    except ValueError as err:
        raise SystemExit(f"Invalid PSK: {err}") from None


async def _client(session, args, **kwargs) -> EnpalLocalApiClient:
    client = EnpalLocalApiClient(session, args.host, _load_psk(args), **kwargs)
    if not await client.connect():
        error = client.last_error
        await client.close()
        raise SystemExit(f"Connection failed: {type(error).__name__}: {error}")
    return client


async def cmd_status(session, args):
    status = await psk_status(session, host_from_url(args.host))
    configured = {True: "yes", False: "no", None: "not reported"}[status.psk_configured]
    print(f"box version:       {status.box_version or 'not reported'}")
    print(f"interface version: {status.api_version or 'not reported'}")
    print(f"PSK configured:    {configured}")
    print(f"setup window:      open for {status.enrolment_for} s"
          if status.enrolment_for else "setup window:      closed")


async def cmd_enrol(session, args):
    host = host_from_url(args.host)
    seconds = (await psk_status(session, host)).enrolment_for
    if not seconds:
        raise SystemExit("Setup window closed: switch the box off for 5-10 minutes first.")
    print(f"Setup window open for {seconds} s. This creates a NEW key; every other client "
          "using the old key is locked out.")
    if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
        raise SystemExit("Aborted.")
    psk = await enrol(session, host)
    channel = await open_session(session, host, psk, timeout=10, heartbeat=None)
    await channel.close()
    if args.psk_file:
        Path(args.psk_file).parent.mkdir(parents=True, exist_ok=True)
        Path(args.psk_file).write_text(psk.hex() + "\n", encoding="utf-8")
        print(f"New PSK verified and written to {args.psk_file}")
    else:
        print("New PSK (verified):")
        print(psk.hex())


async def cmd_keys(session, args):
    client = await _client(session, args)
    try:
        keys = await client.get_all_keys()
    finally:
        await client.close()
    for info in sorted(keys, key=lambda k: k["key"]):
        print(f"{info['key']:<60} {info.get('deviceType') or '-'}")
    print(f"{len(keys)} keys")


async def cmd_get(session, args):
    client = await _client(session, args)
    try:
        results = await client.get_values(args.keys)
    finally:
        await client.close()
    for result in results:
        print(json.dumps(result, ensure_ascii=False))


async def cmd_capture(session, args):
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    count = 0

    with out.open("a", encoding="utf-8") as handle:
        def _write(kind, payload):
            nonlocal count
            count += 1
            handle.write(json.dumps({"t": round(time.monotonic() - started, 3),
                                     "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                                     "kind": kind, "data": payload}, ensure_ascii=False) + "\n")
            handle.flush()

        client = await _client(session, args)
        try:
            _write("keys", await client.get_all_keys())
            seen = {}
            _write("snapshot", [client.raw_value(k) for k in sorted(client._raw)])  # noqa: SLF001
            seen.update({k: json.dumps(v, sort_keys=True) for k, v in client._raw.items()})  # noqa: SLF001
            while time.monotonic() - started < args.seconds:
                await asyncio.sleep(1)
                changed = []
                for key, value in list(client._raw.items()):  # noqa: SLF001
                    encoded = json.dumps(value, sort_keys=True)
                    if seen.get(key) != encoded:
                        seen[key] = encoded
                        changed.append(value)
                if changed:
                    _write("values", changed)
                if not client.is_connected():
                    _write("event", {"disconnected": True,
                                     "error": repr(client.last_error)})
        finally:
            await client.close()
    print(f"{count} records written to {out}")


async def cmd_compare(session, args):
    """Entity ids from the API snapshot vs. those from /deviceMessages."""
    from custom_components.enpal_webparser.const import DEFAULT_GROUPS
    from custom_components.enpal_webparser.utils import make_id, parse_enpal_html_sensors

    client = await _client(session, args)
    try:
        raw = dict(client._raw)  # noqa: SLF001
    finally:
        await client.close()
    by_key = {}
    for key, value in raw.items():
        sensors = api_value_to_sensors(value, (), by_key.get(key))
        if sensors:
            by_key[key] = sensors
    api = {make_id(s["name"]): s for s in build_sensor_list(by_key)}

    url = f"http://{host_from_url(args.host)}/deviceMessages"
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        html_text = await resp.text()
    html = {make_id(s["name"]): s for s in parse_enpal_html_sensors(html_text, DEFAULT_GROUPS, [])}

    print(f"API: {len(api)} entities, HTML: {len(html)} entities")
    print("Only in HTML mode (entity would become stale):")
    for uid in sorted(set(html) - set(api)):
        print(f"  {uid}")
    print("Only in API mode (new entity):")
    for uid in sorted(set(api) - set(html)):
        print(f"  {uid}  [{api[uid].get('raw_key')}]")
    print("Different unit/device class:")
    for uid in sorted(set(api) & set(html)):
        a, h = api[uid], html[uid]
        if (a.get("unit"), a.get("device_class")) != (h.get("unit"), h.get("device_class")):
            print(f"  {uid}: HTML {h.get('unit')}/{h.get('device_class')} "
                  f"API {a.get('unit')}/{a.get('device_class')}")
    if args.out:
        Path(args.out).write_text(json.dumps({"values": list(raw.values())}, indent=1,
                                              ensure_ascii=False), encoding="utf-8")
        print(f"API snapshot written to {args.out}")


async def cmd_wallbox(session, args):
    client = await _client(session, args)
    try:
        if args.action in CHARGE_MODES:
            await client.set_charge_mode(args.action)
        elif args.action == "start":
            await client.start_charging()
        elif args.action == "stop":
            await client.stop_charging()
        print(f"charge mode: {await client.get_charge_mode()}")
    finally:
        await client.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def _add(name, func, help_text):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("host", help="IP address or URL of the Enpal Box")
        p.add_argument("--psk-file", help=f"file with the PSK (default: ${PSK_ENV})")
        p.set_defaults(func=func)
        return p

    _add("status", cmd_status, "box and interface version, PSK state and setup window")
    _add("enrol", cmd_enrol, "get a new PSK (invalidates the old one)").add_argument(
        "--yes", action="store_true", help="do not ask for confirmation")
    _add("keys", cmd_keys, "list all value keys with device type")
    _add("get", cmd_get, "request single values").add_argument("keys", nargs="+")
    capture = _add("capture", cmd_capture, "record the value stream to a JSONL file")
    capture.add_argument("--seconds", type=int, default=300)
    capture.add_argument("--out", default=".local/enpal_api_stream.jsonl")
    _add("compare", cmd_compare, "compare entity ids of API and HTML mode").add_argument(
        "--out", help="also write the API snapshot (fixture format) to this file")
    _add("wallbox", cmd_wallbox, "show or change the wallbox state").add_argument(
        "action", nargs="?", choices=[*CHARGE_MODES, "start", "stop"])

    args = parser.parse_args()

    async def _run():
        async with aiohttp.ClientSession() as session:
            await args.func(session, args)

    try:
        asyncio.run(_run())
    except EnpalApiError as err:
        print(f"{args.command} failed: {type(err).__name__}: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

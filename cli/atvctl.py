#!/usr/bin/env python3
"""Command-line remote control client (`atvctl`) for Apple TV Controller."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import httpx

from backend.controller import PyATVBackend, SimulatedAppleTVBackend
from backend.models import CommandName

DEFAULT_SERVER_URL = os.environ.get("ATV_SERVER_URL", "http://127.0.0.1:8765")


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, default=str))


def _print_error(msg: str) -> int:
    print(f"Error: {msg}", file=sys.stderr)
    return 1


def _handle_http_response(resp: httpx.Response) -> Any:
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text
        raise RuntimeError(f"HTTP {resp.status_code}: {detail}")
    return resp.json()


def _run_http(args: argparse.Namespace) -> int:
    base_url = args.url.rstrip("/")
    with httpx.Client(base_url=base_url, timeout=15.0) as client:
        if args.subcommand == "scan":
            data = _handle_http_response(
                client.get("/api/devices", params={"timeout": args.timeout})
            )
            _print_json(data)
            return 0

        if args.subcommand == "pair":
            start = _handle_http_response(
                client.post(
                    f"/api/devices/{args.device_id}/pair/start",
                    json={"protocol": args.protocol} if args.protocol else None,
                )
            )
            print(start.get("message") or f"Pairing started ({start.get('protocol')})")
            pin = args.pin or input("Enter PIN shown on Apple TV: ").strip()
            device = _handle_http_response(
                client.post(
                    f"/api/devices/{args.device_id}/pair/finish",
                    json={"pin": pin},
                )
            )
            _print_json(device)
            return 0

        if args.subcommand == "connect":
            data = _handle_http_response(
                client.post(f"/api/devices/{args.device_id}/connect")
            )
            _print_json(data)
            return 0

        if args.subcommand == "disconnect":
            state = _handle_http_response(client.get("/api/state"))
            dev_id = args.device_id or (state.get("device") or {}).get("id")
            if not dev_id:
                print("Already disconnected.")
                return 0
            data = _handle_http_response(
                client.post(f"/api/devices/{dev_id}/disconnect")
            )
            _print_json(data)
            return 0

        if args.subcommand == "cmd":
            data = _handle_http_response(
                client.post(
                    "/api/command",
                    json={"command": args.command, "action": args.action},
                )
            )
            _print_json(data)
            return 0

        if args.subcommand == "type":
            data = _handle_http_response(
                client.post(
                    "/api/text",
                    json={"text": args.text, "clear_existing": args.clear},
                )
            )
            _print_json(data)
            return 0

        if args.subcommand == "apps":
            data = _handle_http_response(client.get("/api/apps"))
            _print_json(data)
            return 0

        if args.subcommand == "launch":
            data = _handle_http_response(
                client.post("/api/apps/launch", json={"app_id": args.app_id})
            )
            _print_json(data)
            return 0

        if args.subcommand == "status":
            data = _handle_http_response(client.get("/api/state"))
            _print_json(data)
            return 0

    return _print_error(f"Unknown command: {args.subcommand}")


async def _run_direct(args: argparse.Namespace) -> int:
    backend = (
        SimulatedAppleTVBackend() if args.backend == "simulated" else PyATVBackend()
    )
    try:
        if args.subcommand == "scan":
            devices = await backend.scan(timeout=args.timeout)
            _print_json([d.model_dump(mode="json") for d in devices])
            return 0

        if args.subcommand == "pair":
            start = await backend.start_pairing(args.device_id, protocol=args.protocol)
            print(start.message or f"Pairing started ({start.protocol})")
            pin = args.pin or input("Enter PIN shown on Apple TV: ").strip()
            device = await backend.finish_pairing(args.device_id, pin)
            _print_json(device.model_dump(mode="json"))
            return 0

        # For direct one-shot commands in simulated/pyatv mode, connect to requested device if given
        device_id: Optional[str] = getattr(args, "device_id", None)
        if args.subcommand == "connect":
            if not device_id:
                devices = await backend.scan()
                if not devices:
                    return _print_error("No devices discovered")
                device_id = devices[0].id
            state = await backend.connect(device_id)
            _print_json(state.model_dump(mode="json"))
            return 0

        if args.subcommand == "status":
            state = await backend.get_state()
            _print_json(state.model_dump(mode="json"))
            return 0

        # Auto-connect when --device-id is passed to direct mode
        if device_id:
            if isinstance(backend, SimulatedAppleTVBackend):
                devices = await backend.scan()
                target = next((d for d in devices if d.id == device_id), None)
                if target and not target.paired:
                    await backend.start_pairing(device_id)
                    await backend.finish_pairing(device_id, "1234")
            await backend.connect(device_id)

        if args.subcommand == "cmd":
            state = await backend.send_command(
                CommandName(args.command), action=args.action
            )
            _print_json(state.model_dump(mode="json"))
            return 0

        if args.subcommand == "type":
            state = await backend.send_text(args.text, clear_existing=args.clear)
            _print_json(state.model_dump(mode="json"))
            return 0

        if args.subcommand == "apps":
            apps = await backend.list_apps()
            _print_json([a.model_dump(mode="json") for a in apps])
            return 0

        if args.subcommand == "launch":
            state = await backend.launch_app(args.app_id)
            _print_json(state.model_dump(mode="json"))
            return 0

        if args.subcommand == "disconnect":
            state = await backend.disconnect()
            _print_json(state.model_dump(mode="json"))
            return 0
    finally:
        await backend.disconnect()

    return _print_error(f"Unknown command: {args.subcommand}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="atvctl",
        description="Control an Apple TV via the local server, simulator, or pyatv",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_SERVER_URL,
        help=f"Apple TV Controller server URL (default: {DEFAULT_SERVER_URL})",
    )
    parser.add_argument(
        "--backend",
        choices=["server", "simulated", "pyatv"],
        default="server",
        help="Execution target: 'server' (HTTP API), 'simulated', or 'pyatv'",
    )

    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_scan = sub.add_parser("scan", help="Discover Apple TV devices")
    p_scan.add_argument("--timeout", type=float, default=3.0, help="Scan timeout in seconds")

    p_pair = sub.add_parser("pair", help="Pair with an Apple TV device using a PIN")
    p_pair.add_argument("device_id", help="Target Apple TV device ID")
    p_pair.add_argument("--pin", help="4-8 digit PIN (prompted if omitted)")
    p_pair.add_argument("--protocol", help="Optional protocol (companion/airplay)")

    p_connect = sub.add_parser("connect", help="Connect to a paired Apple TV device")
    p_connect.add_argument("device_id", help="Target Apple TV device ID")

    p_disconnect = sub.add_parser("disconnect", help="Disconnect from current device")
    p_disconnect.add_argument("device_id", nargs="?", help="Optional device ID")

    p_cmd = sub.add_parser("cmd", help="Send a remote control command")
    p_cmd.add_argument(
        "command",
        choices=[c.value for c in CommandName],
        help="Remote command name",
    )
    p_cmd.add_argument(
        "--action",
        choices=["single_tap", "double_tap", "hold"],
        default="single_tap",
        help="Key press action type",
    )
    p_cmd.add_argument("--device-id", help="Device ID (for direct --backend mode)")

    p_type = sub.add_parser("type", help="Send text input to Apple TV")
    p_type.add_argument("text", help="Text to type")
    p_type.add_argument("--clear", action="store_true", help="Clear existing text first")
    p_type.add_argument("--device-id", help="Device ID (for direct --backend mode)")

    p_apps = sub.add_parser("apps", help="List installed apps")
    p_apps.add_argument("--device-id", help="Device ID (for direct --backend mode)")

    p_launch = sub.add_parser("launch", help="Launch an app by bundle ID")
    p_launch.add_argument("app_id", help="Bundle ID (e.g., com.apple.TVWatchList)")
    p_launch.add_argument("--device-id", help="Device ID (for direct --backend mode)")

    sub.add_parser("status", help="Show current controller status")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.backend == "server":
            return _run_http(args)
        return asyncio.run(_run_direct(args))
    except Exception as exc:
        return _print_error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())

"""End-to-end integration tests against a live FastAPI + Uvicorn server and /ws."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from websockets.asyncio.client import connect as ws_connect

from tests.integration.conftest import LiveServer


async def _recv_state(ws, timeout: float = 5.0) -> dict:
    """Receive and parse the next ControllerState JSON snapshot from WebSocket."""
    raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
    data = json.loads(raw)
    assert isinstance(data, dict)
    assert "mode" in data
    assert "connected" in data
    return data


@pytest.mark.asyncio
async def test_e2e_pairing_connect_commands_and_ws_broadcasts(
    live_server: LiveServer,
) -> None:
    """Full lifecycle over real HTTP + real WebSocket against live Uvicorn server."""
    async with httpx.AsyncClient(base_url=live_server.base_url, timeout=10.0) as client:
        # 1. Verify health and initial disconnected state
        health_resp = await client.get("/api/health")
        assert health_resp.status_code == 200
        health = health_resp.json()
        assert health["status"] == "ok"
        assert health["mode"] == "simulated"
        assert health["connected"] is False

        # 2. Open live WebSocket and verify initial snapshot + ping/pong
        async with ws_connect(live_server.ws_url) as ws:
            initial = await _recv_state(ws)
            assert initial["mode"] == "simulated"
            assert initial["connected"] is False
            assert initial["power_state"] == "unknown"

            await ws.send("ping")
            pong = await asyncio.wait_for(ws.recv(), timeout=3.0)
            assert pong == "pong"

            # 3. Discover devices
            devices_resp = await client.get("/api/devices")
            assert devices_resp.status_code == 200
            devices = devices_resp.json()
            assert len(devices) >= 1
            living_room = next(
                (d for d in devices if d["id"] == "sim-living-room-atv"), None
            )
            assert living_room is not None
            assert living_room["name"] == "Living Room Apple TV"
            assert living_room["os_version"] == "27.2"
            assert living_room["paired"] is False

            # Guard: connecting before pairing must fail (400)
            pre_pair_conn = await client.post("/api/devices/sim-living-room-atv/connect")
            assert pre_pair_conn.status_code == 400

            # 4. Start pairing
            pair_start = await client.post(
                "/api/devices/sim-living-room-atv/pair/start",
                json={"protocol": "companion"},
            )
            assert pair_start.status_code == 200
            start_body = pair_start.json()
            assert start_body["device_id"] == "sim-living-room-atv"
            assert start_body["status"] == "awaiting_pin"
            assert start_body["pin_required"] is True

            # 5. Reject wrong PIN (400) and invalid format PIN (422)
            bad_pin = await client.post(
                "/api/devices/sim-living-room-atv/pair/finish",
                json={"pin": "9999"},
            )
            assert bad_pin.status_code == 400
            assert "PIN" in bad_pin.json()["detail"]

            short_pin = await client.post(
                "/api/devices/sim-living-room-atv/pair/finish",
                json={"pin": "12"},
            )
            assert short_pin.status_code == 422

            # 6. Complete pairing with valid PIN 1234 and verify WS broadcast
            good_pin = await client.post(
                "/api/devices/sim-living-room-atv/pair/finish",
                json={"pin": "1234"},
            )
            assert good_pin.status_code == 200
            paired_dev = good_pin.json()
            assert paired_dev["paired"] is True
            ws_after_pair = await _recv_state(ws)
            assert ws_after_pair["connected"] is False

            # 7. Connect and verify WebSocket receives live state update
            conn_resp = await client.post("/api/devices/sim-living-room-atv/connect")
            assert conn_resp.status_code == 200
            conn_state = conn_resp.json()
            assert conn_state["connected"] is True
            assert conn_state["power_state"] == "on"
            assert conn_state["device"]["id"] == "sim-living-room-atv"

            ws_conn = await _recv_state(ws)
            assert ws_conn["connected"] is True
            assert ws_conn["power_state"] == "on"
            assert ws_conn["device"]["id"] == "sim-living-room-atv"
            assert ws_conn["active_app"]["id"] == "com.apple.TVWatchList"

            # 8. Navigation commands -> WS broadcasts
            nav_down = await client.post(
                "/api/command", json={"command": "down", "action": "single_tap"}
            )
            assert nav_down.status_code == 200
            assert nav_down.json()["focus_index"] == 1
            ws_down = await _recv_state(ws)
            assert ws_down["focus_index"] == 1
            assert ws_down["last_command"] == "down"

            nav_right = await client.post("/api/command", json={"command": "right"})
            assert nav_right.status_code == 200
            ws_right = await _recv_state(ws)
            assert ws_right["focus_index"] == 2
            assert ws_right["last_command"] == "right"

            nav_up = await client.post("/api/command", json={"command": "up"})
            assert nav_up.status_code == 200
            ws_up = await _recv_state(ws)
            assert ws_up["focus_index"] == 1
            assert ws_up["last_command"] == "up"

            # 9. Playback commands -> WS broadcasts
            pause_resp = await client.post("/api/command", json={"command": "pause"})
            assert pause_resp.status_code == 200
            ws_pause = await _recv_state(ws)
            assert ws_pause["now_playing"]["playback_state"] == "paused"
            assert ws_pause["last_command"] == "pause"

            play_resp = await client.post(
                "/api/command", json={"command": "play_pause"}
            )
            assert play_resp.status_code == 200
            ws_play = await _recv_state(ws)
            assert ws_play["now_playing"]["playback_state"] == "playing"
            assert ws_play["last_command"] == "play_pause"

            skip_resp = await client.post(
                "/api/command", json={"command": "skip_forward"}
            )
            assert skip_resp.status_code == 200
            ws_skip = await _recv_state(ws)
            assert ws_skip["now_playing"]["position"] > ws_play["now_playing"]["position"]

            # 10. Volume commands -> WS broadcasts
            vol_up = await client.post("/api/command", json={"command": "volume_up"})
            assert vol_up.status_code == 200
            ws_vol_up = await _recv_state(ws)
            assert ws_vol_up["volume"] == 55
            assert ws_vol_up["last_command"] == "volume_up"

            vol_down = await client.post(
                "/api/command", json={"command": "volume_down"}
            )
            assert vol_down.status_code == 200
            ws_vol_down = await _recv_state(ws)
            assert ws_vol_down["volume"] == 50

            # 11. Text input -> WS broadcasts
            text_resp = await client.post(
                "/api/text",
                json={"text": "Severance Season 2", "clear_existing": False},
            )
            assert text_resp.status_code == 200
            ws_text = await _recv_state(ws)
            assert "Severance Season 2" in ws_text["text_history"]

            text_clear = await client.post(
                "/api/text",
                json={"text": "Foundation", "clear_existing": True},
            )
            assert text_clear.status_code == 200
            ws_text_clear = await _recv_state(ws)
            assert ws_text_clear["text_history"] == ["Foundation"]

            # 12. List & launch app -> WS broadcasts
            apps_resp = await client.get("/api/apps")
            assert apps_resp.status_code == 200
            apps = apps_resp.json()
            assert any(a["id"] == "com.spotify.client" for a in apps)

            launch_resp = await client.post(
                "/api/apps/launch", json={"app_id": "com.spotify.client"}
            )
            assert launch_resp.status_code == 200
            ws_launch = await _recv_state(ws)
            assert ws_launch["active_app"]["id"] == "com.spotify.client"
            assert ws_launch["now_playing"]["app_name"] == "Spotify"
            assert ws_launch["now_playing"]["media_type"] == "music"

            # Unknown app -> 404
            bad_app = await client.post(
                "/api/apps/launch", json={"app_id": "com.example.nonexistent"}
            )
            assert bad_app.status_code == 404

            # 13. Power off -> standby transition reflected over WS
            power_off = await client.post("/api/command", json={"command": "turn_off"})
            assert power_off.status_code == 200
            ws_off = await _recv_state(ws)
            assert ws_off["power_state"] == "off"
            assert ws_off["now_playing"]["playback_state"] == "idle"

            # Power back on via turn_on
            power_on = await client.post("/api/command", json={"command": "turn_on"})
            assert power_on.status_code == 200
            ws_on = await _recv_state(ws)
            assert ws_on["power_state"] == "on"

            # 14. Disconnect -> WS broadcast & guarded errors (409)
            disc_wrong = await client.post("/api/devices/sim-bedroom-atv/disconnect")
            assert disc_wrong.status_code == 404

            disc_resp = await client.post("/api/devices/sim-living-room-atv/disconnect")
            assert disc_resp.status_code == 200
            ws_disc = await _recv_state(ws)
            assert ws_disc["connected"] is False
            assert ws_disc["device"] is None
            assert ws_disc["power_state"] == "unknown"

            # Guarded operations while disconnected -> 409 Conflict
            assert (
                await client.post("/api/command", json={"command": "play"})
            ).status_code == 409
            assert (
                await client.post("/api/text", json={"text": "hello"})
            ).status_code == 409
            assert (await client.get("/api/apps")).status_code == 409
            assert (
                await client.post(
                    "/api/apps/launch", json={"app_id": "com.apple.TVWatchList"}
                )
            ).status_code == 409


@pytest.mark.asyncio
async def test_e2e_multiple_ws_clients_receive_broadcasts(
    live_server: LiveServer,
) -> None:
    """Two concurrent WebSocket clients both receive real-time state updates."""
    async with httpx.AsyncClient(base_url=live_server.base_url, timeout=10.0) as client:
        async with ws_connect(live_server.ws_url) as ws1, ws_connect(
            live_server.ws_url
        ) as ws2:
            init1 = await _recv_state(ws1)
            init2 = await _recv_state(ws2)
            assert init1["connected"] is False
            assert init2["connected"] is False

            await client.post("/api/devices/sim-bedroom-atv/pair/start", json={})
            await client.post(
                "/api/devices/sim-bedroom-atv/pair/finish", json={"pin": "1234"}
            )
            # Drain pairing notifications
            await _recv_state(ws1)
            await _recv_state(ws2)

            conn = await client.post("/api/devices/sim-bedroom-atv/connect")
            assert conn.status_code == 200

            s1 = await _recv_state(ws1)
            s2 = await _recv_state(ws2)
            assert s1["connected"] is True
            assert s2["connected"] is True
            assert s1["device"]["id"] == "sim-bedroom-atv"
            assert s2["device"]["id"] == "sim-bedroom-atv"

            await client.post("/api/command", json={"command": "volume_up"})
            v1 = await _recv_state(ws1)
            v2 = await _recv_state(ws2)
            assert v1["volume"] == 55
            assert v2["volume"] == 55

"""FastAPI unit tests against create_app(...) covering all REST endpoints and status codes."""

from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.controller import (
    BackendUnavailableError,
    CommandError,
    SimulatedAppleTVBackend,
)
from backend.server import create_app


class TestHealthAndModeEndpoints:
    def test_health_endpoint(self, api_client: TestClient) -> None:
        resp = api_client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["mode"] == "simulated"
        assert body["connected"] is False
        assert isinstance(body["pyatv_available"], bool)
        assert body["port"] == 8765
        assert isinstance(body["lan_urls"], list)

    def test_mode_switch_rejected_when_injected_backend(
        self, api_client: TestClient
    ) -> None:
        resp = api_client.post("/api/mode", json={"mode": "pyatv"})
        assert resp.status_code == 400
        assert "Mode switching disabled" in resp.json()["detail"]

        bad = api_client.post("/api/mode", json={"mode": "invalid"})
        assert bad.status_code == 422

    def test_mode_switch_works_with_default_app(self) -> None:
        app = create_app()
        with TestClient(app) as client:
            assert client.get("/api/health").json()["mode"] == "simulated"
            resp = client.post("/api/mode", json={"mode": "pyatv"})
            assert resp.status_code == 200
            assert resp.json()["mode"] == "pyatv"
            resp_back = client.post("/api/mode", json={"mode": "simulated"})
            assert resp_back.status_code == 200
            assert resp_back.json()["mode"] == "simulated"


class TestDevicesPairingAndConnectionEndpoints:
    def test_devices_scan_and_validation(self, api_client: TestClient) -> None:
        resp = api_client.get("/api/devices")
        assert resp.status_code == 200
        devices = resp.json()
        assert len(devices) >= 2
        assert devices[0]["id"] == "sim-living-room-atv"

        invalid_timeout = api_client.get("/api/devices?timeout=0")
        assert invalid_timeout.status_code == 422

    def test_pairing_and_connect_status_codes(self, api_client: TestClient) -> None:
        # 404 on unknown device
        assert (
            api_client.post("/api/devices/missing/pair/start").status_code == 404
        )
        assert (
            api_client.post(
                "/api/devices/missing/pair/finish", json={"pin": "1234"}
            ).status_code
            == 404
        )
        assert api_client.post("/api/devices/missing/connect").status_code == 404

        # 400 when connecting before pairing
        unpaired_conn = api_client.post(
            "/api/devices/sim-living-room-atv/connect"
        )
        assert unpaired_conn.status_code == 400

        # 400 when finishing pairing before starting
        early_finish = api_client.post(
            "/api/devices/sim-living-room-atv/pair/finish",
            json={"pin": "1234"},
        )
        assert early_finish.status_code == 400

        # 400 on unsupported protocol
        bad_proto = api_client.post(
            "/api/devices/sim-living-room-atv/pair/start",
            json={"protocol": "dmap"},
        )
        assert bad_proto.status_code == 400

        # Start pairing -> 200
        start = api_client.post("/api/devices/sim-living-room-atv/pair/start")
        assert start.status_code == 200
        assert start.json()["status"] == "awaiting_pin"

        # 422 on invalid PIN schema
        bad_schema = api_client.post(
            "/api/devices/sim-living-room-atv/pair/finish",
            json={"pin": "abc"},
        )
        assert bad_schema.status_code == 422

        # 400 on wrong PIN
        wrong_pin = api_client.post(
            "/api/devices/sim-living-room-atv/pair/finish",
            json={"pin": "9999"},
        )
        assert wrong_pin.status_code == 400

        # 200 on valid PIN
        good_pin = api_client.post(
            "/api/devices/sim-living-room-atv/pair/finish",
            json={"pin": "1234"},
        )
        assert good_pin.status_code == 200
        assert good_pin.json()["paired"] is True

        # Connect -> 200
        conn = api_client.post("/api/devices/sim-living-room-atv/connect")
        assert conn.status_code == 200
        assert conn.json()["connected"] is True

        # Disconnect wrong device -> 404
        wrong_disc = api_client.post(
            "/api/devices/sim-bedroom-atv/disconnect"
        )
        assert wrong_disc.status_code == 404

        # Disconnect connected device -> 200
        disc = api_client.post("/api/devices/sim-living-room-atv/disconnect")
        assert disc.status_code == 200
        assert disc.json()["connected"] is False


class TestControlAndAppEndpoints:
    def _pair_and_connect(self, client: TestClient) -> None:
        assert (
            client.post("/api/devices/sim-living-room-atv/pair/start").status_code
            == 200
        )
        assert (
            client.post(
                "/api/devices/sim-living-room-atv/pair/finish",
                json={"pin": "1234"},
            ).status_code
            == 200
        )
        assert (
            client.post("/api/devices/sim-living-room-atv/connect").status_code
            == 200
        )

    def test_not_connected_returns_409(self, api_client: TestClient) -> None:
        assert (
            api_client.post("/api/command", json={"command": "home"}).status_code
            == 409
        )
        assert api_client.post("/api/mute").status_code == 409
        assert (
            api_client.post("/api/text", json={"text": "hello"}).status_code == 409
        )
        assert api_client.get("/api/apps").status_code == 409
        assert (
            api_client.post(
                "/api/apps/launch", json={"app_id": "com.netflix.Netflix"}
            ).status_code
            == 409
        )

    def test_state_command_text_and_apps_happy_paths_and_errors(
        self, api_client: TestClient
    ) -> None:
        # Artwork returns 404 before connecting
        assert api_client.get("/api/artwork").status_code == 404

        self._pair_and_connect(api_client)

        state_resp = api_client.get("/api/state")
        assert state_resp.status_code == 200
        assert state_resp.json()["connected"] is True
        assert state_resp.json()["now_playing"]["artwork_url"]

        art_resp = api_client.get("/api/artwork")
        assert art_resp.status_code == 200
        assert "svg" in art_resp.headers.get("content-type", "")
        assert b"<svg" in art_resp.content

        cmd_resp = api_client.post(
            "/api/command", json={"command": "volume_up", "action": "single_tap"}
        )
        assert cmd_resp.status_code == 200
        assert cmd_resp.json()["volume"] == 55
        assert cmd_resp.json()["last_command"] == "volume_up"

        mute_resp = api_client.post("/api/mute")
        assert mute_resp.status_code == 200
        assert mute_resp.json()["muted"] is True
        assert mute_resp.json()["volume"] == 0

        unmute_resp = api_client.post("/api/mute")
        assert unmute_resp.status_code == 200
        assert unmute_resp.json()["muted"] is False
        assert unmute_resp.json()["volume"] == 55

        # 422 on invalid command or action
        assert (
            api_client.post("/api/command", json={"command": "bogus"}).status_code
            == 422
        )
        assert (
            api_client.post(
                "/api/command", json={"command": "up", "action": "smash"}
            ).status_code
            == 422
        )

        # Text input 200 and 422
        text_resp = api_client.post(
            "/api/text", json={"text": "Foundation", "clear_existing": False}
        )
        assert text_resp.status_code == 200
        assert text_resp.json()["text_history"] == ["Foundation"]
        assert api_client.post("/api/text", json={"text": ""}).status_code == 422

        # Apps list + launch 200 / 404 / 422
        apps_resp = api_client.get("/api/apps")
        assert apps_resp.status_code == 200
        assert len(apps_resp.json()) == 6

        launch_resp = api_client.post(
            "/api/apps/launch", json={"app_id": "com.netflix.Netflix"}
        )
        assert launch_resp.status_code == 200
        assert launch_resp.json()["active_app"]["id"] == "com.netflix.Netflix"

        unknown_app = api_client.post(
            "/api/apps/launch", json={"app_id": "com.missing.App"}
        )
        assert unknown_app.status_code == 404

        empty_app = api_client.post("/api/apps/launch", json={"app_id": ""})
        assert empty_app.status_code == 422

    async def test_async_client_and_error_handlers_502_503(self) -> None:
        backend = SimulatedAppleTVBackend()
        backend.scan = AsyncMock(side_effect=BackendUnavailableError("pyatv missing"))  # type: ignore[method-assign]
        backend.send_command = AsyncMock(side_effect=CommandError("socket reset"))  # type: ignore[method-assign]
        app = create_app(backend=backend)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            scan_resp = await client.get("/api/devices")
            assert scan_resp.status_code == 503
            assert "pyatv missing" in scan_resp.json()["detail"]

            cmd_resp = await client.post("/api/command", json={"command": "up"})
            assert cmd_resp.status_code == 502
            assert "socket reset" in cmd_resp.json()["detail"]

    def test_websocket_receives_initial_state_ping_and_updates(
        self, api_client: TestClient
    ) -> None:
        with api_client.websocket_connect("/ws") as ws:
            initial = ws.receive_json()
            assert initial["mode"] == "simulated"
            assert initial["connected"] is False

            ws.send_text("ping")
            assert ws.receive_text() == "pong"

            api_client.post("/api/devices/sim-living-room-atv/pair/start")
            api_client.post(
                "/api/devices/sim-living-room-atv/pair/finish",
                json={"pin": "1234"},
            )
            paired_msg = ws.receive_json()
            assert paired_msg["connected"] is False

            api_client.post("/api/devices/sim-living-room-atv/connect")
            conn_msg = ws.receive_json()
            assert conn_msg["connected"] is True
            assert conn_msg["device"]["id"] == "sim-living-room-atv"

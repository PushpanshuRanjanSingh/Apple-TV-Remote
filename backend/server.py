"""FastAPI application and WebSocket hub for the Apple TV Controller."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import Body, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.controller import (
    AppNotFoundError,
    AppleTVBackend,
    BackendUnavailableError,
    CommandError,
    ControllerError,
    DeviceNotFoundError,
    NotConnectedError,
    PairingError,
    PyATVBackend,
    SimulatedAppleTVBackend,
)
from backend.models import (
    AppInfo,
    AppLaunchRequest,
    CommandRequest,
    ControllerState,
    DeviceInfo,
    ModeSwitchRequest,
    PairingFinishRequest,
    PairingStartResponse,
    TextInputRequest,
)

logger = logging.getLogger(__name__)

DEFAULT_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class PairingStartBody(BaseModel):
    """Optional pairing initiation options."""

    protocol: Optional[str] = None


class _WebSocketHub:
    """Manages active WebSocket clients and broadcasts ControllerState snapshots."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, initial_state: ControllerState) -> None:
        await websocket.accept()
        async with self._lock:
            self._clients.add(websocket)
        await websocket.send_json(initial_state.model_dump(mode="json"))

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(websocket)

    async def broadcast(self, state: ControllerState) -> None:
        payload = state.model_dump(mode="json")
        async with self._lock:
            clients = list(self._clients)
        stale: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._clients.discard(ws)


def _pyatv_is_installed() -> bool:
    return importlib.util.find_spec("pyatv") is not None


def _get_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.append(ip)
        finally:
            sock.close()
    except OSError:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = str(info[4][0])
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def create_app(
    backend: Optional[AppleTVBackend] = None,
    frontend_dir: Optional[Path] = None,
) -> FastAPI:
    """Create and configure the FastAPI Apple TV Controller application."""

    ws_hub = _WebSocketHub()
    explicit_backend = backend is not None

    if backend is not None:
        backends: dict[str, AppleTVBackend] = {backend.mode: backend}
        active_mode = backend.mode
    else:
        default_mode = os.environ.get("ATV_BACKEND_MODE", "simulated").lower()
        if default_mode not in ("simulated", "pyatv"):
            default_mode = "simulated"
        backends = {
            "simulated": SimulatedAppleTVBackend(),
            "pyatv": PyATVBackend(),
        }
        active_mode = default_mode

    state_holder: dict[str, Any] = {
        "mode": active_mode,
        "unsubscribe": None,
    }

    def get_backend() -> AppleTVBackend:
        return backends[state_holder["mode"]]

    def attach_subscription(target: AppleTVBackend) -> None:
        prev_unsub: Optional[Callable[[], None]] = state_holder.get("unsubscribe")
        if prev_unsub is not None:
            prev_unsub()

        async def _on_state(new_state: ControllerState) -> None:
            await ws_hub.broadcast(new_state)

        state_holder["unsubscribe"] = target.subscribe(_on_state)

    attach_subscription(get_backend())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        prev_unsub: Optional[Callable[[], None]] = state_holder.get("unsubscribe")
        if prev_unsub is not None:
            prev_unsub()
        for b in backends.values():
            try:
                await b.disconnect()
            except Exception:
                pass

    app = FastAPI(
        title="Apple TV Controller API",
        version="0.1.0",
        description="Remote control server for Apple TV (tvOS 27.x) with Simulator and pyatv backends",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.get_backend = get_backend
    app.state.ws_hub = ws_hub

    @app.exception_handler(DeviceNotFoundError)
    async def handle_device_not_found(_request: Any, exc: DeviceNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(AppNotFoundError)
    async def handle_app_not_found(_request: Any, exc: AppNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(NotConnectedError)
    async def handle_not_connected(_request: Any, exc: NotConnectedError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(PairingError)
    async def handle_pairing_error(_request: Any, exc: PairingError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(BackendUnavailableError)
    async def handle_backend_unavailable(
        _request: Any, exc: BackendUnavailableError
    ) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(CommandError)
    async def handle_command_error(_request: Any, exc: CommandError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(ControllerError)
    async def handle_controller_error(_request: Any, exc: ControllerError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        current = get_backend()
        current_state = await current.get_state()
        host = os.environ.get("ATV_HOST", "0.0.0.0")
        port = int(os.environ.get("ATV_PORT", "8765"))
        return {
            "status": "ok",
            "mode": current.mode,
            "connected": current_state.connected,
            "pyatv_available": _pyatv_is_installed(),
            "listen_host": host,
            "port": port,
            "lan_urls": [f"http://{ip}:{port}" for ip in _get_lan_ips()],
        }

    @app.post("/api/mode", response_model=ControllerState)
    async def switch_mode(payload: ModeSwitchRequest) -> ControllerState:
        if payload.mode not in backends:
            if explicit_backend:
                raise HTTPException(
                    status_code=400,
                    detail=f"Mode switching disabled for injected '{state_holder['mode']}' backend",
                )
            raise HTTPException(status_code=400, detail=f"Unsupported mode: {payload.mode}")

        if payload.mode != state_holder["mode"]:
            await get_backend().disconnect()
            state_holder["mode"] = payload.mode
            attach_subscription(get_backend())

        new_state = await get_backend().get_state()
        await ws_hub.broadcast(new_state)
        return new_state

    @app.get("/api/devices", response_model=list[DeviceInfo])
    async def list_devices(
        timeout: float = Query(default=3.0, ge=0.1, le=30.0),
        host: Optional[str] = Query(default=None, description="Optional comma-separated IP(s) for unicast scan"),
    ) -> list[DeviceInfo]:
        backend_inst = get_backend()
        if host and host.strip():
            hosts = [h.strip() for h in host.split(",") if h.strip()]
            try:
                return await backend_inst.scan(timeout=timeout, hosts=hosts)
            except TypeError:
                return await backend_inst.scan(timeout=timeout)
        return await backend_inst.scan(timeout=timeout)

    @app.post("/api/devices/{device_id}/pair/start", response_model=PairingStartResponse)
    async def start_pairing(
        device_id: str,
        payload: Optional[PairingStartBody] = Body(default=None),
    ) -> PairingStartResponse:
        protocol = payload.protocol if payload else None
        return await get_backend().start_pairing(device_id, protocol=protocol)

    @app.post("/api/devices/{device_id}/pair/finish", response_model=DeviceInfo)
    async def finish_pairing(
        device_id: str,
        payload: PairingFinishRequest,
    ) -> DeviceInfo:
        return await get_backend().finish_pairing(device_id, payload.pin)

    @app.post("/api/devices/{device_id}/connect", response_model=ControllerState)
    async def connect_device(device_id: str) -> ControllerState:
        return await get_backend().connect(device_id)

    @app.post("/api/devices/{device_id}/disconnect", response_model=ControllerState)
    async def disconnect_device(device_id: str) -> ControllerState:
        current = get_backend()
        current_state = await current.get_state()
        if (
            current_state.connected
            and current_state.device is not None
            and current_state.device.id != device_id
        ):
            raise DeviceNotFoundError(f"Device '{device_id}' is not the active connection")
        return await current.disconnect()

    @app.post("/api/devices/{device_id}/unpair", response_model=ControllerState)
    async def unpair_device(device_id: str) -> ControllerState:
        return await get_backend().unpair(device_id)

    @app.get("/api/state", response_model=ControllerState)
    async def get_state() -> ControllerState:
        return await get_backend().get_state()

    @app.get("/api/artwork")
    async def get_artwork() -> Response:
        art = await get_backend().get_artwork()
        if art is None:
            raise HTTPException(status_code=404, detail="No artwork available")
        data, media_type = art
        return Response(
            content=data,
            media_type=media_type,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/command", response_model=ControllerState)
    async def send_command(payload: CommandRequest) -> ControllerState:
        return await get_backend().send_command(payload.command, action=payload.action)

    @app.post("/api/mute", response_model=ControllerState)
    async def toggle_mute() -> ControllerState:
        return await get_backend().mute()

    @app.post("/api/text", response_model=ControllerState)
    async def send_text(payload: TextInputRequest) -> ControllerState:
        return await get_backend().send_text(
            payload.text, clear_existing=payload.clear_existing
        )

    @app.get("/api/apps", response_model=list[AppInfo])
    async def list_apps() -> list[AppInfo]:
        return await get_backend().list_apps()

    @app.post("/api/apps/launch", response_model=ControllerState)
    async def launch_app(payload: AppLaunchRequest) -> ControllerState:
        return await get_backend().launch_app(payload.app_id)

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        current_state = await get_backend().get_state()
        await ws_hub.connect(websocket, current_state)
        try:
            while True:
                msg = await websocket.receive_text()
                if msg.strip().lower() == "ping":
                    await websocket.send_text("pong")
        except WebSocketDisconnect:
            await ws_hub.disconnect(websocket)
        except Exception:
            await ws_hub.disconnect(websocket)

    static_root = frontend_dir or DEFAULT_FRONTEND_DIR
    if static_root.exists() and static_root.is_dir():
        app.mount("/", StaticFiles(directory=str(static_root), html=True), name="frontend")

    return app


app = create_app()


def main() -> None:
    """Launch Uvicorn bound to 0.0.0.0:8765 (configurable via ATV_HOST/ATV_PORT)."""
    import uvicorn

    host = os.environ.get("ATV_HOST", "0.0.0.0")
    port = int(os.environ.get("ATV_PORT", "8765"))
    uvicorn.run("backend.server:app", host=host, port=port)


if __name__ == "__main__":
    main()

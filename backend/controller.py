"""Apple TV control backends: abstract interface, SimulatedAppleTVBackend, and PyATVBackend."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import html
import importlib
import inspect
import json
import logging
import os
import re
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, Optional

from backend.models import (
    AppInfo,
    CommandName,
    ControllerState,
    DeviceInfo,
    NowPlayingState,
    PairingStartResponse,
)

logger = logging.getLogger(__name__)

StateCallback = Callable[[ControllerState], Optional[Awaitable[None]]]


class ControllerError(Exception):
    """Base error for Apple TV controller operations."""


class DeviceNotFoundError(ControllerError):
    """Raised when a target Apple TV device cannot be found."""


class AppNotFoundError(ControllerError):
    """Raised when a target tvOS app cannot be found."""


class NotConnectedError(ControllerError):
    """Raised when an operation requires an active device connection."""


class PairingError(ControllerError):
    """Raised when pairing fails or is in an invalid state."""


class BackendUnavailableError(ControllerError):
    """Raised when the requested backend dependency (e.g., pyatv) is unavailable."""


class CommandError(ControllerError):
    """Raised when dispatching a command or text input fails."""


class AppleTVBackend(ABC):
    """Abstract interface for controlling an Apple TV device."""

    @property
    @abstractmethod
    def mode(self) -> Literal["simulated", "pyatv"]:
        """Return the backend mode identifier."""

    @abstractmethod
    async def scan(self, timeout: float = 3.0) -> list[DeviceInfo]:
        """Discover available Apple TV devices."""

    @abstractmethod
    async def start_pairing(
        self, device_id: str, protocol: Optional[str] = None
    ) -> PairingStartResponse:
        """Initiate pairing with a discovered Apple TV."""

    @abstractmethod
    async def finish_pairing(self, device_id: str, pin: str) -> DeviceInfo:
        """Complete pairing using the PIN displayed on the TV."""

    @abstractmethod
    async def connect(self, device_id: str) -> ControllerState:
        """Connect to a paired Apple TV device."""

    @abstractmethod
    async def disconnect(self) -> ControllerState:
        """Disconnect from the currently connected Apple TV device."""

    async def unpair(self, device_id: str) -> ControllerState:
        """Forget saved pairing credentials for a device and disconnect if active."""
        _ = device_id
        return await self.disconnect()

    @abstractmethod
    async def send_command(
        self, command: CommandName, action: str = "single_tap"
    ) -> ControllerState:
        """Send a remote control command to the connected device."""

    async def mute(self) -> ControllerState:
        """Toggle mute on the connected Apple TV."""
        return await self.send_command(CommandName.VOLUME_DOWN)

    @abstractmethod
    async def send_text(
        self, text: str, clear_existing: bool = False
    ) -> ControllerState:
        """Send text input to an active text field on the connected device."""

    @abstractmethod
    async def list_apps(self) -> list[AppInfo]:
        """List installed applications on the connected Apple TV."""

    @abstractmethod
    async def launch_app(self, app_id: str) -> ControllerState:
        """Launch an installed application by bundle identifier."""

    @abstractmethod
    async def get_state(self) -> ControllerState:
        """Return the current controller state snapshot."""

    async def get_artwork(self) -> Optional[tuple[bytes, str]]:
        """Return raw (image_bytes, mime_type) for currently playing media, if available."""
        return None

    @abstractmethod
    def subscribe(self, callback: StateCallback) -> Callable[[], None]:
        """Register a listener for state updates and return an unsubscribe callback."""


_SIMULATED_ARTWORK_THEMES: dict[str, tuple[str, str, str]] = {
    "Apple TV+": ("#0b2239", "#136f8a", "#5ac8fa"),
    "YouTube": ("#2b090c", "#9e1c24", "#ff453a"),
    "Netflix": ("#1c0508", "#7c0a15", "#e50914"),
    "Prime Video": ("#061a2e", "#0d578a", "#00a8e1"),
    "Spotify": ("#081e12", "#147a3f", "#1db954"),
    "Screensaver": ("#111936", "#374680", "#82c2ff"),
}


def _artwork_token(np_state: NowPlayingState) -> str:
    key = "|".join(
        [
            np_state.app_name or "",
            np_state.title or "",
            np_state.artist or "",
            np_state.album or "",
        ]
    )
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _render_simulated_artwork_svg(np_state: NowPlayingState) -> bytes:
    """Generate crisp Music-player-style SVG cover art for simulated media."""
    app_name = np_state.app_name or "Apple TV"
    title = np_state.title or app_name
    subtitle = np_state.artist or np_state.album or "Apple TV"
    bg1, bg2, accent = _SIMULATED_ARTWORK_THEMES.get(
        app_name, ("#141926", "#2c3650", "#0a84ff")
    )
    monogram = "".join(word[0] for word in app_name.split()[:2]).upper() or "TV"
    safe_app = html.escape(app_name[:26])
    safe_title = html.escape(title[:34])
    safe_sub = html.escape(subtitle[:38])
    safe_mono = html.escape(monogram)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 600" width="600" height="600">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{bg1}"/>
      <stop offset="55%" stop-color="{bg2}"/>
      <stop offset="100%" stop-color="#07090f"/>
    </linearGradient>
    <radialGradient id="glow" cx="72%" cy="24%" r="60%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.55"/>
      <stop offset="100%" stop-color="{accent}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="600" height="600" rx="44" fill="url(#bg)"/>
  <rect width="600" height="600" rx="44" fill="url(#glow)"/>
  <circle cx="445" cy="145" r="110" fill="{accent}" fill-opacity="0.14"/>
  <circle cx="445" cy="145" r="56" fill="{accent}" fill-opacity="0.22"/>
  <rect x="44" y="44" width="120" height="40" rx="20" fill="rgba(255,255,255,0.12)" stroke="rgba(255,255,255,0.22)"/>
  <text x="104" y="70" text-anchor="middle" fill="#ffffff" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="18" font-weight="600">{safe_mono}</text>
  <text x="48" y="395" fill="rgba(255,255,255,0.72)" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="22" font-weight="600">{safe_app}</text>
  <text x="48" y="452" fill="#ffffff" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="34" font-weight="700">{safe_title}</text>
  <text x="48" y="498" fill="rgba(255,255,255,0.68)" font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="23" font-weight="500">{safe_sub}</text>
</svg>"""
    return svg.encode("utf-8")


_SIMULATED_PRESETS: dict[str, NowPlayingState] = {
    "com.apple.TVWatchList": NowPlayingState(
        title="Severance — S2E1: Hello, Ms. Cobel",
        artist="Apple Original",
        album="Severance",
        app_name="Apple TV+",
        media_type="tv",
        playback_state="playing",
        position=420,
        duration=2880,
        artwork_url="/api/artwork?v=severance",
    ),
    "com.google.ios.youtube": NowPlayingState(
        title="M4 Max Mac Studio Review",
        artist="Tech Channel",
        album="YouTube 4K",
        app_name="YouTube",
        media_type="video",
        playback_state="playing",
        position=135,
        duration=940,
        artwork_url="/api/artwork?v=youtube",
    ),
    "com.netflix.Netflix": NowPlayingState(
        title="Dark — S1E1: Secrets",
        artist="Netflix",
        album="Dark",
        app_name="Netflix",
        media_type="tv",
        playback_state="playing",
        position=210,
        duration=3120,
        artwork_url="/api/artwork?v=netflix",
    ),
    "com.amazon.aiv.AIVApp": NowPlayingState(
        title="The Expanse — S1E1: Dulcinea",
        artist="Prime Video",
        album="The Expanse",
        app_name="Prime Video",
        media_type="tv",
        playback_state="playing",
        position=180,
        duration=2760,
        artwork_url="/api/artwork?v=prime",
    ),
    "com.spotify.client": NowPlayingState(
        title="Midnight City",
        artist="M83",
        album="Hurry Up, We're Dreaming",
        app_name="Spotify",
        media_type="music",
        playback_state="playing",
        position=64,
        duration=243,
        artwork_url="/api/artwork?v=spotify",
    ),
    "com.apple.TVSettings": NowPlayingState(
        title=None,
        artist=None,
        album=None,
        app_name="Settings",
        media_type="unknown",
        playback_state="idle",
        position=0,
        duration=0,
        artwork_url=None,
    ),
}


class SimulatedAppleTVBackend(AppleTVBackend):
    """Deterministic stateful Apple TV simulator for offline testing and demos."""

    def __init__(self, expected_pin: str = "1234") -> None:
        self._expected_pin = expected_pin
        self._devices: dict[str, DeviceInfo] = {
            "sim-living-room-atv": DeviceInfo(
                id="sim-living-room-atv",
                name="Living Room Apple TV",
                address="192.168.1.42",
                model="Apple TV 4K (3rd gen)",
                os_version="27.2",
                paired=False,
                connected=False,
                protocols=["companion", "airplay"],
                requires_pin=True,
            ),
            "sim-bedroom-atv": DeviceInfo(
                id="sim-bedroom-atv",
                name="Bedroom Apple TV",
                address="192.168.1.43",
                model="Apple TV 4K (2nd gen)",
                os_version="27.2",
                paired=False,
                connected=False,
                protocols=["companion", "airplay"],
                requires_pin=True,
            ),
        }
        self._apps: list[AppInfo] = [
            AppInfo(id="com.apple.TVWatchList", name="Apple TV+", active=False),
            AppInfo(id="com.google.ios.youtube", name="YouTube", active=False),
            AppInfo(id="com.netflix.Netflix", name="Netflix", active=False),
            AppInfo(id="com.amazon.aiv.AIVApp", name="Prime Video", active=False),
            AppInfo(id="com.spotify.client", name="Spotify", active=False),
            AppInfo(id="com.apple.TVSettings", name="Settings", active=False),
        ]
        self._pending_pairing: dict[str, str] = {}
        self._pre_mute_volume: int = 50
        self._subscribers: list[StateCallback] = []
        self._state = ControllerState(
            mode="simulated",
            connected=False,
            device=None,
            power_state="unknown",
            volume=50,
            active_app=None,
            focus_index=0,
            now_playing=NowPlayingState(),
            last_command=None,
            text_history=[],
            updated_at=datetime.now(timezone.utc),
        )

    @property
    def mode(self) -> Literal["simulated", "pyatv"]:
        return "simulated"

    async def _notify(self) -> None:
        self._state.updated_at = datetime.now(timezone.utc)
        snapshot = self._state.model_copy(deep=True)
        for callback in list(self._subscribers):
            try:
                result = callback(snapshot)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:  # pragma: no cover - defensive subscriber isolation
                logger.warning("Subscriber notification failed: %s", exc)

    def _require_connected(self) -> DeviceInfo:
        if not self._state.connected or self._state.device is None:
            raise NotConnectedError("No Apple TV device is currently connected")
        return self._state.device

    async def scan(
        self, timeout: float = 3.0, hosts: Optional[list[str]] = None
    ) -> list[DeviceInfo]:
        _ = timeout
        devices = [device.model_copy(deep=True) for device in self._devices.values()]
        if hosts:
            host_set = {h.strip() for h in hosts if h.strip()}
            devices = [d for d in devices if d.address in host_set]
        return devices

    async def start_pairing(
        self, device_id: str, protocol: Optional[str] = None
    ) -> PairingStartResponse:
        device = self._devices.get(device_id)
        if device is None:
            raise DeviceNotFoundError(f"Device '{device_id}' not found")
        chosen_protocol = protocol or "companion"
        if chosen_protocol not in device.protocols:
            raise PairingError(
                f"Protocol '{chosen_protocol}' not supported by '{device.name}'"
            )
        self._pending_pairing[device_id] = chosen_protocol
        return PairingStartResponse(
            device_id=device_id,
            status="awaiting_pin",
            protocol=chosen_protocol,
            pin_required=True,
            message=f"Enter PIN {self._expected_pin} displayed on {device.name}",
        )

    async def finish_pairing(self, device_id: str, pin: str) -> DeviceInfo:
        device = self._devices.get(device_id)
        if device is None:
            raise DeviceNotFoundError(f"Device '{device_id}' not found")
        if device_id not in self._pending_pairing:
            raise PairingError(f"Pairing has not been started for '{device_id}'")
        if pin.strip() != self._expected_pin:
            raise PairingError("Invalid PIN code")
        self._pending_pairing.pop(device_id, None)
        device.paired = True
        if self._state.device and self._state.device.id == device_id:
            self._state.device.paired = True
        await self._notify()
        return device.model_copy(deep=True)

    async def connect(self, device_id: str) -> ControllerState:
        device = self._devices.get(device_id)
        if device is None:
            raise DeviceNotFoundError(f"Device '{device_id}' not found")
        if not device.paired:
            raise PairingError(
                f"Device '{device.name}' must be paired before connecting"
            )
        for dev in self._devices.values():
            dev.connected = dev.id == device_id
        self._state.connected = True
        self._state.device = device.model_copy(deep=True)
        self._state.paired_protocols = list(device.protocols)
        self._state.needs_airplay_pairing = False
        self._state.power_state = "on"
        if self._state.active_app is None:
            default_app = self._apps[0]
            for app in self._apps:
                app.active = app.id == default_app.id
            self._state.active_app = default_app.model_copy(deep=True)
            self._state.now_playing = _SIMULATED_PRESETS[default_app.id].model_copy(
                deep=True
            )
        await self._notify()
        return self._state.model_copy(deep=True)

    async def disconnect(self) -> ControllerState:
        for dev in self._devices.values():
            dev.connected = False
        self._state.connected = False
        self._state.device = None
        self._state.power_state = "unknown"
        self._state.paired_protocols = []
        self._state.needs_airplay_pairing = False
        await self._notify()
        return self._state.model_copy(deep=True)

    async def unpair(self, device_id: str) -> ControllerState:
        device = self._devices.get(device_id)
        if device is None:
            raise DeviceNotFoundError(f"Device '{device_id}' not found")
        self._pending_pairing.pop(device_id, None)
        device.paired = False
        device.connected = False
        if self._state.connected and self._state.device and self._state.device.id == device_id:
            self._state.connected = False
            self._state.device = None
            self._state.power_state = "unknown"
        await self._notify()
        return self._state.model_copy(deep=True)

    async def send_command(
        self, command: CommandName, action: str = "single_tap"
    ) -> ControllerState:
        _ = action
        self._require_connected()

        if command == CommandName.TURN_ON:
            self._state.power_state = "on"
        elif command == CommandName.TURN_OFF:
            self._state.power_state = "off"
            self._state.now_playing.playback_state = "idle"
        elif command == CommandName.SCREENSAVER:
            self._state.power_state = "on"
            self._state.now_playing = NowPlayingState(
                title="Aerial Screensaver — California Coast",
                app_name="Screensaver",
                media_type="video",
                playback_state="playing",
                position=0,
                duration=300,
                artwork_url="/api/artwork?v=screensaver",
            )
        elif command in (CommandName.UP, CommandName.LEFT):
            self._state.focus_index = max(0, self._state.focus_index - 1)
        elif command in (CommandName.DOWN, CommandName.RIGHT):
            self._state.focus_index += 1
        elif command == CommandName.SELECT:
            if self._state.power_state == "off":
                self._state.power_state = "on"
        elif command == CommandName.MENU:
            self._state.focus_index = max(0, self._state.focus_index - 1)
        elif command in (CommandName.HOME, CommandName.TOP_MENU):
            self._state.power_state = "on"
            self._state.focus_index = 0
            for app in self._apps:
                app.active = False
            self._state.active_app = None
            self._state.now_playing.playback_state = "idle"
        elif command == CommandName.PLAY:
            self._state.power_state = "on"
            if self._state.now_playing.title is None:
                self._state.now_playing = _SIMULATED_PRESETS[
                    "com.apple.TVWatchList"
                ].model_copy(deep=True)
            self._state.now_playing.playback_state = "playing"
        elif command == CommandName.PAUSE:
            self._state.now_playing.playback_state = "paused"
        elif command == CommandName.PLAY_PAUSE:
            self._state.power_state = "on"
            if self._state.now_playing.playback_state == "playing":
                self._state.now_playing.playback_state = "paused"
            else:
                if self._state.now_playing.title is None:
                    self._state.now_playing = _SIMULATED_PRESETS[
                        "com.apple.TVWatchList"
                    ].model_copy(deep=True)
                self._state.now_playing.playback_state = "playing"
        elif command == CommandName.NEXT:
            self._state.now_playing.position = 0
            if self._state.now_playing.playback_state == "idle":
                self._state.now_playing.playback_state = "playing"
            if self._state.now_playing.title:
                self._state.now_playing.title = (
                    f"{self._state.now_playing.title.split(' (Next)')[0]} (Next)"
                )
        elif command == CommandName.PREVIOUS:
            self._state.now_playing.position = 0
            if self._state.now_playing.title:
                self._state.now_playing.title = self._state.now_playing.title.replace(
                    " (Next)", ""
                )
        elif command == CommandName.SKIP_FORWARD:
            cap = self._state.now_playing.duration or 3600
            self._state.now_playing.position = min(
                cap, self._state.now_playing.position + 15
            )
        elif command == CommandName.SKIP_BACKWARD:
            self._state.now_playing.position = max(
                0, self._state.now_playing.position - 15
            )
        elif command == CommandName.VOLUME_UP:
            self._state.volume = min(100, self._state.volume + 5)
            if self._state.volume > 0:
                self._state.muted = False
        elif command == CommandName.VOLUME_DOWN:
            self._state.volume = max(0, self._state.volume - 5)
            if self._state.volume == 0:
                self._state.muted = True

        self._state.last_command = command
        await self._notify()
        return self._state.model_copy(deep=True)

    async def mute(self) -> ControllerState:
        self._require_connected()
        if not self._state.muted:
            if self._state.volume > 0:
                self._pre_mute_volume = self._state.volume
            self._state.volume = 0
            self._state.muted = True
        else:
            self._state.volume = self._pre_mute_volume or 50
            self._state.muted = False
        await self._notify()
        return self._state.model_copy(deep=True)

    async def send_text(
        self, text: str, clear_existing: bool = False
    ) -> ControllerState:
        self._require_connected()
        if clear_existing:
            self._state.text_history = [text]
        else:
            self._state.text_history.append(text)
        await self._notify()
        return self._state.model_copy(deep=True)

    async def list_apps(self) -> list[AppInfo]:
        self._require_connected()
        return [app.model_copy(deep=True) for app in self._apps]

    async def launch_app(self, app_id: str) -> ControllerState:
        self._require_connected()
        target: Optional[AppInfo] = None
        for app in self._apps:
            if app.id == app_id:
                app.active = True
                target = app
            else:
                app.active = False

        if target is None:
            raise AppNotFoundError(f"Application '{app_id}' not found")

        self._state.power_state = "on"
        self._state.active_app = target.model_copy(deep=True)
        preset = _SIMULATED_PRESETS.get(app_id)
        self._state.now_playing = (
            preset.model_copy(deep=True)
            if preset
            else NowPlayingState(app_name=target.name, playback_state="idle")
        )
        await self._notify()
        return self._state.model_copy(deep=True)

    async def get_state(self) -> ControllerState:
        return self._state.model_copy(deep=True)

    async def get_artwork(self) -> Optional[tuple[bytes, str]]:
        if not self._state.connected or not self._state.now_playing.title:
            return None
        return _render_simulated_artwork_svg(self._state.now_playing), "image/svg+xml"

    def subscribe(self, callback: StateCallback) -> Callable[[], None]:
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

        return unsubscribe


class PyATVBackend(AppleTVBackend):
    """Real Apple TV hardware adapter powered by pyatv (Companion/AirPlay/MRP)."""

    def __init__(
        self,
        credentials_path: Optional[Path] = None,
        pyatv_module: Any = None,
        keepalive_interval: float = 3.0,
        remote_name: Optional[str] = None,
    ) -> None:
        default_path = Path(
            os.environ.get(
                "ATV_CREDENTIALS_PATH",
                str(Path.home() / ".apple_tv_controller" / "credentials.json"),
            )
        )
        self._credentials_path = credentials_path or default_path
        self._pyatv_module = pyatv_module
        self._keepalive_interval = keepalive_interval
        self._remote_name = remote_name or os.environ.get(
            "ATV_REMOTE_NAME", "Pushpanshu's Server"
        )

        self._configs: dict[str, Any] = {}
        self._devices: dict[str, DeviceInfo] = {}
        self._pairing_sessions: dict[str, tuple[Any, Any]] = {}
        self._atv: Any = None
        self._connected_device_id: Optional[str] = None
        self._keepalive_task: Optional[asyncio.Task[None]] = None
        self._intentional_disconnect: bool = False
        self._subscribers: list[StateCallback] = []
        self._credentials: dict[str, dict[str, str]] = self._load_credentials()
        self._artwork_cache_key: Optional[str] = None
        self._artwork_data: Optional[tuple[bytes, str]] = None
        self._pre_mute_volume: float = 40.0
        self._state = ControllerState(mode="pyatv")

    @property
    def mode(self) -> Literal["simulated", "pyatv"]:
        return "pyatv"

    def _get_pyatv(self) -> Any:
        if self._pyatv_module is not None:
            return self._pyatv_module
        try:
            self._pyatv_module = importlib.import_module("pyatv")
            return self._pyatv_module
        except ModuleNotFoundError as exc:
            if exc.name != "pyatv":
                missing_module = exc.name or "an unknown module"
                raise BackendUnavailableError(
                    f"pyatv could not be imported because required module "
                    f"'{missing_module}' is unavailable: {exc}"
                ) from exc
            raise BackendUnavailableError(
                "pyatv is not installed in the current Python environment. "
                "Install it with `pip install pyatv` (Python 3.11-3.13 recommended if "
                "native wheels are unavailable for Python 3.15) or use Simulated mode."
            ) from exc
        except ImportError as exc:
            raise BackendUnavailableError(
                f"pyatv could not be imported in the current Python environment: {exc}"
            ) from exc

    def _load_credentials(self) -> dict[str, dict[str, str]]:
        if not self._credentials_path.exists():
            return {}
        try:
            raw = json.loads(self._credentials_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {
                    str(k): {str(pk): str(pv) for pk, pv in v.items()}
                    for k, v in raw.items()
                    if isinstance(v, dict)
                }
        except Exception as exc:
            logger.warning("Failed to read credentials from %s: %s", self._credentials_path, exc)
        return {}

    def _save_credentials(self) -> None:
        self._credentials_path.parent.mkdir(parents=True, exist_ok=True)
        self._credentials_path.write_text(
            json.dumps(self._credentials, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        try:
            os.chmod(self._credentials_path, 0o600)
        except OSError:
            pass

    def _protocol_name(self, proto: Any) -> str:
        name = getattr(proto, "name", str(proto))
        return str(name).lower().replace("protocol.", "")

    def _resolve_protocol(self, pyatv_mod: Any, proto_name: str) -> Any:
        const = getattr(pyatv_mod, "const", None)
        protocol_enum = getattr(const, "Protocol", None) if const else None
        if protocol_enum is None:
            return proto_name
        mapping = {
            "companion": getattr(protocol_enum, "Companion", "companion"),
            "airplay": getattr(protocol_enum, "AirPlay", "airplay"),
            "mrp": getattr(protocol_enum, "MRP", "mrp"),
            "dmap": getattr(protocol_enum, "DMAP", "dmap"),
            "raop": getattr(protocol_enum, "RAOP", "raop"),
        }
        return mapping.get(proto_name.lower(), proto_name)

    def _apply_saved_credentials(self, pyatv_mod: Any, device_id: str, config: Any) -> None:
        saved = self._credentials.get(device_id, {})
        for proto_name, cred in saved.items():
            proto = self._resolve_protocol(pyatv_mod, proto_name)
            try:
                config.set_credentials(proto, cred)
            except Exception as exc:
                logger.debug("Could not apply %s credentials: %s", proto_name, exc)

    def _config_to_device_info(self, config: Any) -> DeviceInfo:
        device_id = str(getattr(config, "identifier", None) or getattr(config, "address", "unknown"))
        name = str(getattr(config, "name", "Apple TV"))
        address = str(getattr(config, "address", ""))
        dev_info = getattr(config, "device_info", None)
        model = str(getattr(dev_info, "model_str", None) or getattr(dev_info, "model", "Apple TV"))
        os_version = str(getattr(dev_info, "version", None) or "unknown")
        services = getattr(config, "services", []) or []
        protocols = [
            self._protocol_name(getattr(svc, "protocol", "companion"))
            for svc in services
        ] or ["companion", "airplay"]
        # Deduplicate while preserving order
        seen: set[str] = set()
        unique_protocols: list[str] = []
        for proto in protocols:
            if proto not in seen:
                seen.add(proto)
                unique_protocols.append(proto)
        has_creds = bool(self._credentials.get(device_id)) or any(
            getattr(svc, "credentials", None) for svc in services
        )
        return DeviceInfo(
            id=device_id,
            name=name,
            address=address,
            model=model,
            os_version=os_version,
            paired=has_creds,
            connected=(device_id == self._connected_device_id and self._atv is not None),
            protocols=unique_protocols,
            requires_pin=True,
        )

    async def _notify(self) -> None:
        self._state.updated_at = datetime.now(timezone.utc)
        snapshot = self._state.model_copy(deep=True)
        for callback in list(self._subscribers):
            try:
                result = callback(snapshot)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:  # pragma: no cover
                logger.warning("Subscriber notification failed: %s", exc)

    def _is_apple_tv_config(self, config: Any) -> bool:
        """Filter out non-TV AirPlay receivers such as Macs, HomePods, and AirPort."""
        dev_info = getattr(config, "device_info", None)
        if dev_info is None:
            return True

        os_obj = getattr(dev_info, "operating_system", None)
        os_name = str(getattr(os_obj, "name", os_obj) or "").lower()
        if os_name in ("macos", "airportos"):
            return False

        model_obj = getattr(dev_info, "model", None)
        model_name = str(getattr(model_obj, "name", model_obj) or "").lower()
        if model_name in {
            "homepod",
            "homepodmini",
            "homepodgen2",
            "airportexpress",
            "airportexpressgen2",
            "music",
        }:
            return False
        if model_name in {
            "appletvgen1",
            "gen2",
            "gen3",
            "gen4",
            "gen4k",
            "appletv4kgen2",
            "appletv4kgen3",
        }:
            return True

        model_str = str(getattr(dev_info, "model_str", None) or "").lower()
        if any(
            tok in model_str
            for tok in (
                "macbook",
                "imac",
                "macmini",
                "macpro",
                "mac studio",
                "homepod",
                "airport",
                "iphone",
                "ipad",
            )
        ) or re.match(r"^mac\d+,", model_str):
            return False
        if "apple tv" in model_str or "appletv" in model_str:
            return True
        if os_name == "tvos":
            return True
        return not model_str and os_name in ("", "unknown") and model_name in ("", "unknown")

    def _is_auth_or_pairing_error(self, exc: Exception) -> bool:
        if isinstance(exc, PairingError):
            return True
        if self._pyatv_module is not None:
            exceptions_mod = getattr(self._pyatv_module, "exceptions", None)
            auth_err = getattr(exceptions_mod, "AuthenticationError", None)
            pair_err = getattr(exceptions_mod, "PairingError", None)
            if auth_err and isinstance(exc, auth_err):
                return True
            if pair_err and isinstance(exc, pair_err):
                return True
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "authentication",
                "not paired",
                "pair-verify",
                "invalid credentials",
                "pairing",
            )
        )

    def _clear_device_credentials(self, device_id: str) -> None:
        changed = device_id in self._credentials
        self._credentials.pop(device_id, None)
        if changed:
            self._save_credentials()
        if device_id in self._devices:
            self._devices[device_id].paired = False
            self._devices[device_id].connected = False
        cfg = self._configs.get(device_id)
        if cfg is not None:
            for svc in getattr(cfg, "services", []) or []:
                if hasattr(svc, "credentials"):
                    try:
                        svc.credentials = None
                    except Exception:
                        pass

    async def scan(
        self, timeout: float = 3.0, hosts: Optional[list[str]] = None
    ) -> list[DeviceInfo]:
        pyatv_mod = self._get_pyatv()
        loop = asyncio.get_running_loop()
        if hosts:
            configs = await pyatv_mod.scan(loop, timeout=timeout, hosts=hosts)
        else:
            configs = await pyatv_mod.scan(loop, timeout=timeout)
        devices: list[DeviceInfo] = []
        self._configs.clear()
        self._devices.clear()
        for config in configs:
            if not self._is_apple_tv_config(config):
                continue
            info = self._config_to_device_info(config)
            self._configs[info.id] = config
            self._devices[info.id] = info
            devices.append(info.model_copy(deep=True))
        return devices

    async def start_pairing(
        self, device_id: str, protocol: Optional[str] = None
    ) -> PairingStartResponse:
        pyatv_mod = self._get_pyatv()
        if device_id not in self._configs:
            await self.scan(timeout=3.0)
        config = self._configs.get(device_id)
        if config is None:
            raise DeviceNotFoundError(f"Apple TV '{device_id}' not found on network")

        device_info = self._devices[device_id]
        chosen_name = protocol or (
            "companion"
            if "companion" in device_info.protocols
            else device_info.protocols[0]
        )
        proto = self._resolve_protocol(pyatv_mod, chosen_name)
        loop = asyncio.get_running_loop()
        try:
            try:
                pairing = await pyatv_mod.pair(
                    config, proto, loop, name=self._remote_name
                )
            except TypeError:
                pairing = await pyatv_mod.pair(config, proto, loop)
            await pairing.begin()
        except Exception as exc:
            raise PairingError(f"Failed to start pairing: {exc}") from exc

        self._pairing_sessions[device_id] = (pairing, chosen_name)
        pin_required = bool(getattr(pairing, "device_provides_pin", True))
        return PairingStartResponse(
            device_id=device_id,
            status="awaiting_pin",
            protocol=chosen_name,
            pin_required=pin_required,
            message=f"Enter the PIN shown on {device_info.name}",
        )

    async def finish_pairing(self, device_id: str, pin: str) -> DeviceInfo:
        if device_id not in self._pairing_sessions:
            raise PairingError(f"No active pairing session for '{device_id}'")
        pairing, proto_name = self._pairing_sessions.pop(device_id)
        try:
            pin_val: Any = int(pin) if pin.isdigit() else pin
            try:
                pairing.pin(pin_val)
            except TypeError:
                pairing.pin(str(pin))
            await pairing.finish()
            if not getattr(pairing, "has_paired", False):
                raise PairingError("Apple TV rejected the pairing PIN")
            service = getattr(pairing, "service", None)
            creds = getattr(service, "credentials", None)
            if creds:
                self._credentials.setdefault(device_id, {})[proto_name] = str(creds)
                self._save_credentials()
            device = self._devices.get(device_id)
            if device is None:
                device = self._config_to_device_info(self._configs[device_id])
            device.paired = True
            self._devices[device_id] = device
            if self._connected_device_id == device_id:
                await self.connect(device_id)
            return device.model_copy(deep=True)
        except PairingError:
            raise
        except Exception as exc:
            raise PairingError(f"Pairing failed: {exc}") from exc
        finally:
            close_fn = getattr(pairing, "close", None)
            if close_fn is not None:
                res = close_fn()
                if inspect.isawaitable(res):
                    await res

    async def _stop_keepalive(self) -> None:
        if self._keepalive_task is not None:
            self._keepalive_task.cancel()
            try:
                await self._keepalive_task
            except asyncio.CancelledError:
                pass
            self._keepalive_task = None

    async def _handle_revoked_pairing(self, device_id: str) -> None:
        self._clear_device_credentials(device_id)
        await self.disconnect()

    def _attach_device_listener(self, device_id: str, atv: Any) -> None:
        loop = asyncio.get_running_loop()
        backend_ref = self

        class _Listener:
            def connection_lost(self, exception: Exception) -> None:
                if backend_ref._intentional_disconnect:
                    return
                logger.warning("Apple TV connection lost (%s)", exception)
                loop.create_task(backend_ref._on_connection_dropped(device_id))

            def connection_closed(self) -> None:
                if backend_ref._intentional_disconnect:
                    return
                logger.info("Apple TV closed the connection")
                loop.create_task(backend_ref._on_connection_dropped(device_id))

        try:
            atv.listener = _Listener()
        except Exception:
            pass

        push_updater = getattr(atv, "push_updater", None)
        if push_updater is not None and hasattr(push_updater, "start"):
            class _PushListener:
                def playstatus_update(self, _updater: Any, playstatus: Any) -> None:
                    _ = playstatus
                    loop.create_task(backend_ref._on_push_update())

                def playstatus_error(self, _updater: Any, exception: Exception) -> None:
                    logger.debug("Push update error: %s", exception)

            try:
                push_updater.listener = _PushListener()
                push_updater.start()
            except Exception as exc:
                logger.debug("Push updater setup skipped: %s", exc)

    async def _on_push_update(self) -> None:
        if self._atv is None:
            return
        try:
            await self._refresh_state_from_atv()
            await self._notify()
        except Exception as exc:
            logger.debug("Push state refresh skipped: %s", exc)

    async def _on_connection_dropped(self, device_id: str) -> None:
        if self._intentional_disconnect or self._connected_device_id != device_id:
            return
        try:
            await self._reconnect(device_id)
        except Exception as exc:
            logger.warning("Connection drop recovery failed (%s)", exc)
            if self._is_auth_or_pairing_error(exc):
                await self._handle_revoked_pairing(device_id)
            else:
                await self.disconnect()

    async def _keepalive_loop(self) -> None:
        while self._atv is not None and self._connected_device_id is not None:
            try:
                await asyncio.sleep(self._keepalive_interval)
                if self._atv is None:
                    break
                before = self._state.model_dump(exclude={"updated_at"})
                await self._refresh_state_from_atv()
                after = self._state.model_dump(exclude={"updated_at"})
                if after != before:
                    await self._notify()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Keepalive probe failed (%s); attempting reconnect", exc)
                device_id = self._connected_device_id
                if not device_id:
                    break
                try:
                    await self._reconnect(device_id)
                except Exception as reconn_exc:
                    logger.error("Reconnect failed: %s", reconn_exc)
                    if self._is_auth_or_pairing_error(reconn_exc):
                        await self._handle_revoked_pairing(device_id)
                    else:
                        await self.disconnect()
                    break

    async def _reconnect(self, device_id: str) -> None:
        if self._atv is not None:
            try:
                self._atv.listener = None
            except Exception:
                pass
            close_fn = getattr(self._atv, "close", None)
            if close_fn:
                res = close_fn()
                if inspect.isawaitable(res):
                    await res
            self._atv = None
        pyatv_mod = self._get_pyatv()
        config = self._configs.get(device_id)
        if config is None:
            raise DeviceNotFoundError(f"Device '{device_id}' config unavailable")
        self._apply_saved_credentials(pyatv_mod, device_id, config)
        self._atv = await pyatv_mod.connect(config, asyncio.get_running_loop())
        self._attach_device_listener(device_id, self._atv)

    async def _refresh_state_from_atv(self) -> None:
        if self._atv is None:
            return
        power = getattr(self._atv, "power", None)
        if power is not None:
            try:
                raw_power = getattr(power, "power_state", None)
                power_str = str(getattr(raw_power, "name", raw_power)).lower()
                if "on" in power_str:
                    self._state.power_state = "on"
                elif "off" in power_str:
                    self._state.power_state = "off"
                else:
                    self._state.power_state = "unknown"
            except Exception as exc:
                if "not supported" not in str(exc).lower():
                    raise

        audio = getattr(self._atv, "audio", None)
        if audio is not None:
            try:
                vol = getattr(audio, "volume", None)
                if isinstance(vol, (int, float)):
                    self._state.volume = max(0, min(100, int(round(vol))))
            except Exception as exc:
                if "not supported" not in str(exc).lower():
                    raise

        metadata = getattr(self._atv, "metadata", None)
        if metadata is not None:
            playing_fn = getattr(metadata, "playing", None)
            if playing_fn is not None:
                try:
                    playing = playing_fn()
                    if inspect.isawaitable(playing):
                        playing = await playing
                except Exception as exc:
                    if "not supported" not in str(exc).lower():
                        raise
                    playing = None
                if playing is not None:
                    raw_state = str(
                        getattr(
                            getattr(playing, "device_state", None),
                            "name",
                            getattr(playing, "device_state", "idle"),
                        )
                    ).lower()
                    if "playing" in raw_state:
                        pb_state: Literal["playing", "paused", "stopped", "idle"] = "playing"
                    elif "paused" in raw_state:
                        pb_state = "paused"
                    elif "stopped" in raw_state:
                        pb_state = "stopped"
                    else:
                        pb_state = "idle"

                    raw_media = str(
                        getattr(
                            getattr(playing, "media_type", None),
                            "name",
                            getattr(playing, "media_type", "unknown"),
                        )
                    ).lower()
                    media_type: Literal["video", "music", "tv", "unknown"] = (
                        raw_media if raw_media in ("video", "music", "tv") else "unknown"
                    )
                    try:
                        app_obj = getattr(metadata, "app", None)
                        app_name = getattr(app_obj, "name", None) if app_obj else None
                        app_id = (
                            getattr(app_obj, "identifier", None) if app_obj else None
                        )
                    except Exception:
                        app_name = None
                        app_id = None
                    if app_name and app_id:
                        self._state.active_app = AppInfo(
                            id=str(app_id), name=str(app_name), active=True
                        )
                    now_playing = NowPlayingState(
                        title=getattr(playing, "title", None),
                        artist=getattr(playing, "artist", None),
                        album=getattr(playing, "album", None),
                        app_name=app_name,
                        media_type=media_type,
                        playback_state=pb_state,
                        position=max(0, int(getattr(playing, "position", 0) or 0)),
                        duration=max(0, int(getattr(playing, "total_time", 0) or 0)),
                    )
                    art_key = _artwork_token(now_playing)
                    if pb_state == "idle" and not now_playing.title:
                        self._artwork_cache_key = None
                        self._artwork_data = None
                    else:
                        if art_key != self._artwork_cache_key:
                            self._artwork_cache_key = art_key
                            self._artwork_data = None
                            artwork_fn = getattr(metadata, "artwork", None)
                            if artwork_fn is not None:
                                try:
                                    art = artwork_fn(width=600, height=600)
                                    if inspect.isawaitable(art):
                                        art = await art
                                    art_bytes = getattr(art, "bytes", None) if art else None
                                    art_mime = (
                                        getattr(art, "mimetype", None) if art else None
                                    ) or "image/jpeg"
                                    if isinstance(art_bytes, (bytes, bytearray)) and art_bytes:
                                        self._artwork_data = (bytes(art_bytes), str(art_mime))
                                except Exception as art_exc:
                                    logger.debug("Artwork fetch skipped: %s", art_exc)
                        if self._artwork_data is not None:
                            now_playing.artwork_url = f"/api/artwork?v={art_key}"
                    self._state.now_playing = now_playing

    async def connect(self, device_id: str) -> ControllerState:
        pyatv_mod = self._get_pyatv()
        if device_id not in self._configs:
            await self.scan(timeout=3.0)
        config = self._configs.get(device_id)
        if config is None:
            raise DeviceNotFoundError(f"Apple TV '{device_id}' not found")

        await self.disconnect()
        self._intentional_disconnect = False
        self._apply_saved_credentials(pyatv_mod, device_id, config)
        try:
            self._atv = await pyatv_mod.connect(config, asyncio.get_running_loop())
        except Exception as exc:
            if self._is_auth_or_pairing_error(exc):
                self._clear_device_credentials(device_id)
                await self._notify()
                raise PairingError(
                    f"Pairing was revoked or rejected by '{device_id}'. Please pair again."
                ) from exc
            raise CommandError(f"Failed to connect to '{device_id}': {exc}") from exc

        self._attach_device_listener(device_id, self._atv)
        self._connected_device_id = device_id
        device = self._devices.get(device_id) or self._config_to_device_info(config)
        device.connected = True
        device.paired = True
        self._devices[device_id] = device

        self._state.connected = True
        self._state.device = device.model_copy(deep=True)
        saved_protos = sorted(self._credentials.get(device_id, {}).keys())
        self._state.paired_protocols = saved_protos
        self._state.needs_airplay_pairing = (
            "airplay" in device.protocols and "airplay" not in saved_protos
        )
        try:
            await self._refresh_state_from_atv()
        except Exception as exc:
            logger.debug("Initial state refresh failed: %s", exc)

        if self._keepalive_interval > 0:
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())

        await self._notify()
        return self._state.model_copy(deep=True)

    async def disconnect(self) -> ControllerState:
        self._intentional_disconnect = True
        await self._stop_keepalive()
        if self._atv is not None:
            try:
                self._atv.listener = None
            except Exception:
                pass
            close_fn = getattr(self._atv, "close", None)
            if close_fn is not None:
                res = close_fn()
                if inspect.isawaitable(res):
                    await res
            self._atv = None
        if self._connected_device_id and self._connected_device_id in self._devices:
            self._devices[self._connected_device_id].connected = False
        self._connected_device_id = None
        self._artwork_cache_key = None
        self._artwork_data = None
        self._state.connected = False
        self._state.device = None
        self._state.power_state = "unknown"
        self._state.paired_protocols = []
        self._state.needs_airplay_pairing = False
        self._intentional_disconnect = False
        await self._notify()
        return self._state.model_copy(deep=True)

    async def unpair(self, device_id: str) -> ControllerState:
        if self._connected_device_id == device_id:
            await self.disconnect()
        self._clear_device_credentials(device_id)
        await self._notify()
        return self._state.model_copy(deep=True)

    def _require_atv(self) -> Any:
        if self._atv is None:
            raise NotConnectedError("Not connected to any Apple TV device")
        return self._atv

    def _map_input_action(self, action: str) -> Any:
        pyatv_mod = self._get_pyatv()
        const = getattr(pyatv_mod, "const", None)
        input_action = getattr(const, "InputAction", None) if const else None
        if input_action is None:
            return None
        mapping = {
            "single_tap": getattr(input_action, "SingleTap", None),
            "double_tap": getattr(input_action, "DoubleTap", None),
            "hold": getattr(input_action, "Hold", None),
        }
        return mapping.get(action)

    async def _invoke_remote(self, method_name: str, action: str) -> None:
        atv = self._require_atv()
        rc = getattr(atv, "remote_control", None)
        if rc is None or not hasattr(rc, method_name):
            raise CommandError(f"Remote control does not support '{method_name}'")
        fn = getattr(rc, method_name)
        mapped_action = self._map_input_action(action)
        if mapped_action is not None:
            try:
                sig = inspect.signature(fn)
                if "action" in sig.parameters:
                    res = fn(action=mapped_action)
                    if inspect.isawaitable(res):
                        await res
                    return
            except (ValueError, TypeError):
                pass
        res = fn()
        if inspect.isawaitable(res):
            await res

    async def send_command(
        self, command: CommandName, action: str = "single_tap"
    ) -> ControllerState:
        atv = self._require_atv()
        try:
            if command in (
                CommandName.UP,
                CommandName.DOWN,
                CommandName.LEFT,
                CommandName.RIGHT,
                CommandName.SELECT,
                CommandName.MENU,
                CommandName.HOME,
                CommandName.TOP_MENU,
                CommandName.PLAY,
                CommandName.PAUSE,
                CommandName.PLAY_PAUSE,
                CommandName.NEXT,
                CommandName.PREVIOUS,
                CommandName.SKIP_FORWARD,
                CommandName.SKIP_BACKWARD,
            ):
                await self._invoke_remote(command.value, action)
            elif command in (CommandName.VOLUME_UP, CommandName.VOLUME_DOWN):
                audio = getattr(atv, "audio", None)
                method = command.value
                if audio is not None and hasattr(audio, method):
                    try:
                        res = getattr(audio, method)()
                        if inspect.isawaitable(res):
                            await asyncio.wait_for(res, timeout=1.2)
                    except (asyncio.TimeoutError, Exception) as vol_exc:
                        if not isinstance(vol_exc, asyncio.TimeoutError) and "not supported" not in str(vol_exc).lower():
                            raise
                        await self._invoke_remote(method, action)
                else:
                    await self._invoke_remote(method, action)
                if command == CommandName.VOLUME_UP:
                    self._state.muted = False
            elif command == CommandName.TURN_ON:
                power = getattr(atv, "power", None)
                if power is None or not hasattr(power, "turn_on"):
                    raise CommandError("Power interface unavailable on this device")
                res = power.turn_on()
                if inspect.isawaitable(res):
                    await res
                self._state.power_state = "on"
            elif command == CommandName.TURN_OFF:
                power = getattr(atv, "power", None)
                if power is None or not hasattr(power, "turn_off"):
                    raise CommandError("Power interface unavailable on this device")
                res = power.turn_off()
                if inspect.isawaitable(res):
                    await res
                self._state.power_state = "off"
            elif command == CommandName.SCREENSAVER:
                rc = getattr(atv, "remote_control", None)
                if rc is not None and hasattr(rc, "screensaver"):
                    await self._invoke_remote("screensaver", action)
                else:
                    await self._invoke_remote("home", "hold")
        except ControllerError:
            raise
        except Exception as exc:
            if self._is_auth_or_pairing_error(exc) and self._connected_device_id:
                await self._handle_revoked_pairing(self._connected_device_id)
                raise PairingError(
                    "Pairing was revoked by the Apple TV. Please pair again."
                ) from exc
            raise CommandError(f"Command '{command.value}' failed: {exc}") from exc

        self._state.last_command = command
        try:
            await self._refresh_state_from_atv()
        except Exception as exc:
            logger.debug("Post-command state refresh failed: %s", exc)
        await self._notify()
        return self._state.model_copy(deep=True)

    async def mute(self) -> ControllerState:
        atv = self._require_atv()
        audio = getattr(atv, "audio", None)
        target_muted = not self._state.muted
        used_set_volume = False

        if audio is not None and hasattr(audio, "set_volume"):
            try:
                cur_vol = float(getattr(audio, "volume", 0) or 0)
                if target_muted:
                    if cur_vol > 0:
                        self._pre_mute_volume = cur_vol
                    res = audio.set_volume(0.0)
                else:
                    restore_vol = self._pre_mute_volume if self._pre_mute_volume > 0 else 40.0
                    res = audio.set_volume(float(restore_vol))
                if inspect.isawaitable(res):
                    await asyncio.wait_for(res, timeout=1.5)
                used_set_volume = True
            except (asyncio.TimeoutError, Exception) as exc:
                logger.debug("set_volume mute fallback to HID volume steps: %s", exc)

        if not used_set_volume:
            # Fallback for HDMI-CEC / IR receivers without absolute volume support
            step_cmd = "volume_down" if target_muted else "volume_up"
            steps = 16 if target_muted else 8
            for _ in range(steps):
                try:
                    await self._invoke_remote(step_cmd, "single_tap")
                except Exception as exc:
                    raise CommandError(f"Mute fallback failed: {exc}") from exc

        self._state.muted = target_muted
        try:
            await self._refresh_state_from_atv()
        except Exception as exc:
            logger.debug("Post-mute state refresh failed: %s", exc)
        if target_muted:
            self._state.volume = 0
        await self._notify()
        return self._state.model_copy(deep=True)

    async def send_text(
        self, text: str, clear_existing: bool = False
    ) -> ControllerState:
        atv = self._require_atv()
        keyboard = getattr(atv, "keyboard", None)
        if keyboard is None:
            raise CommandError("Keyboard interface unavailable on this device")
        try:
            if clear_existing and hasattr(keyboard, "text_set"):
                res = keyboard.text_set(text)
            elif hasattr(keyboard, "text_append"):
                res = keyboard.text_append(text)
            elif hasattr(keyboard, "text_set"):
                res = keyboard.text_set(text)
            else:
                raise CommandError("Keyboard input method not supported")
            if inspect.isawaitable(res):
                await res
        except ControllerError:
            raise
        except Exception as exc:
            raise CommandError(f"Text input failed: {exc}") from exc

        if clear_existing:
            self._state.text_history = [text]
        else:
            self._state.text_history.append(text)
        await self._notify()
        return self._state.model_copy(deep=True)

    async def list_apps(self) -> list[AppInfo]:
        atv = self._require_atv()
        apps_iface = getattr(atv, "apps", None)
        if apps_iface is None or not hasattr(apps_iface, "app_list"):
            raise CommandError("Apps interface unavailable on this device")
        try:
            raw_apps = await apps_iface.app_list()
        except Exception as exc:
            raise CommandError(f"Failed to list apps: {exc}") from exc

        active_id = self._state.active_app.id if self._state.active_app else None
        result: list[AppInfo] = []
        for app in raw_apps:
            app_id = str(getattr(app, "identifier", None) or getattr(app, "id", ""))
            app_name = str(getattr(app, "name", app_id))
            if app_id:
                result.append(
                    AppInfo(id=app_id, name=app_name, active=(app_id == active_id))
                )
        return result

    async def launch_app(self, app_id: str) -> ControllerState:
        atv = self._require_atv()
        apps_iface = getattr(atv, "apps", None)
        if apps_iface is None or not hasattr(apps_iface, "launch_app"):
            raise CommandError("Apps interface unavailable on this device")
        try:
            res = apps_iface.launch_app(app_id)
            if inspect.isawaitable(res):
                await res
        except Exception as exc:
            raise CommandError(f"Failed to launch app '{app_id}': {exc}") from exc

        self._state.active_app = AppInfo(id=app_id, name=app_id, active=True)
        try:
            apps = await self.list_apps()
            for app in apps:
                if app.id == app_id:
                    self._state.active_app = app.model_copy(update={"active": True})
                    break
            await self._refresh_state_from_atv()
        except Exception as exc:
            logger.debug("Post-launch refresh failed: %s", exc)
        await self._notify()
        return self._state.model_copy(deep=True)

    async def get_state(self) -> ControllerState:
        if self._atv is not None:
            try:
                await self._refresh_state_from_atv()
            except Exception as exc:
                logger.debug("State refresh failed: %s", exc)
        return self._state.model_copy(deep=True)

    async def get_artwork(self) -> Optional[tuple[bytes, str]]:
        if self._atv is None:
            return None
        return self._artwork_data

    def subscribe(self, callback: StateCallback) -> Callable[[], None]:
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

        return unsubscribe

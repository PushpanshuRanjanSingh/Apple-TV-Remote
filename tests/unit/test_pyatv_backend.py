"""Unit tests for PyATVBackend using mocked pyatv internals."""

from __future__ import annotations

import json
import sys
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.controller import (
    BackendUnavailableError,
    CommandError,
    DeviceNotFoundError,
    NotConnectedError,
    PairingError,
    PyATVBackend,
)
from backend.models import CommandName


class FakeProtocol(Enum):
    Companion = 1
    AirPlay = 2
    MRP = 3
    DMAP = 4
    RAOP = 5


class FakeInputAction(Enum):
    SingleTap = 1
    DoubleTap = 2
    Hold = 3


class FakePowerState(Enum):
    On = 1
    Off = 2


class FakeDeviceState(Enum):
    Playing = 1
    Paused = 2
    Stopped = 3
    Idle = 4


class FakeMediaType(Enum):
    Video = 1
    Music = 2
    TV = 3
    Unknown = 4


def _make_fake_config(
    identifier: str = "AA:BB:CC:DD:EE:FF",
    name: str = "Living Room ATV",
    address: str = "192.168.1.99",
    protocols: list[FakeProtocol] | None = None,
    credentials: str | None = None,
) -> MagicMock:
    protos = protocols if protocols is not None else [FakeProtocol.Companion, FakeProtocol.AirPlay]
    services = [SimpleNamespace(protocol=p, credentials=credentials) for p in protos]
    cfg = MagicMock()
    cfg.identifier = identifier
    cfg.name = name
    cfg.address = address
    cfg.device_info = SimpleNamespace(model_str="Apple TV 4K", version="27.2")
    cfg.services = services
    cfg.set_credentials = MagicMock()
    return cfg


def _make_fake_atv() -> MagicMock:
    atv = MagicMock()
    atv.close = MagicMock()
    atv._rc_calls = []

    class FakeRemoteControl:
        pass

    for method in (
        "up",
        "down",
        "left",
        "right",
        "select",
        "menu",
        "home",
        "top_menu",
        "play",
        "pause",
        "play_pause",
        "next",
        "previous",
        "skip_forward",
        "skip_backward",
    ):
        recorder = AsyncMock()

        async def _method(action=None, _rec=recorder, _name=method):
            atv._rc_calls.append((_name, action))
            return await _rec(action=action)

        _method.mock = recorder  # type: ignore[attr-defined]
        setattr(FakeRemoteControl, method, staticmethod(_method))

    atv.remote_control = FakeRemoteControl()

    atv.audio = SimpleNamespace(
        volume=65.4,
        volume_up=AsyncMock(),
        volume_down=AsyncMock(),
    )
    atv.power = SimpleNamespace(
        power_state=FakePowerState.On,
        turn_on=AsyncMock(),
        turn_off=AsyncMock(),
    )
    atv.keyboard = SimpleNamespace(
        text_set=AsyncMock(),
        text_append=AsyncMock(),
    )
    atv.apps = SimpleNamespace(
        app_list=AsyncMock(
            return_value=[
                SimpleNamespace(identifier="com.apple.TVWatchList", name="Apple TV"),
                SimpleNamespace(identifier="com.netflix.Netflix", name="Netflix"),
            ]
        ),
        launch_app=AsyncMock(),
    )
    playing_obj = SimpleNamespace(
        device_state=FakeDeviceState.Playing,
        media_type=FakeMediaType.TV,
        title="Silo",
        artist="Apple Original",
        album="Silo S2",
        position=120,
        total_time=3000,
    )
    atv.metadata = SimpleNamespace(
        playing=AsyncMock(return_value=playing_obj),
        app=SimpleNamespace(name="Apple TV"),
    )
    return atv


def _make_fake_pyatv(config: MagicMock, atv: MagicMock) -> SimpleNamespace:
    pairing = MagicMock()
    pairing.device_provides_pin = True
    pairing.has_paired = True
    pairing.service = SimpleNamespace(credentials="cred-token-xyz")
    pairing.begin = AsyncMock()
    pairing.pin = MagicMock()
    pairing.finish = AsyncMock()
    pairing.close = AsyncMock()

    return SimpleNamespace(
        const=SimpleNamespace(Protocol=FakeProtocol, InputAction=FakeInputAction),
        scan=AsyncMock(return_value=[config]),
        pair=AsyncMock(return_value=pairing),
        connect=AsyncMock(return_value=atv),
        _pairing=pairing,
    )


class TestPyATVImportAndScan:
    async def test_missing_pyatv_raises_backend_unavailable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "pyatv", None)
        backend = PyATVBackend(credentials_path=tmp_path / "creds.json")
        assert backend.mode == "pyatv"
        with pytest.raises(BackendUnavailableError, match="pyatv is not installed"):
            await backend.scan()

    async def test_missing_pyatv_dependency_is_reported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def import_with_missing_dependency(_name: str) -> None:
            raise ModuleNotFoundError("No module named 'zeroconf'", name="zeroconf")

        monkeypatch.setattr(
            "backend.controller.importlib.import_module",
            import_with_missing_dependency,
        )
        backend = PyATVBackend(credentials_path=tmp_path / "creds.json")
        with pytest.raises(
            BackendUnavailableError,
            match="required module 'zeroconf' is unavailable",
        ):
            await backend.scan()

    async def test_scan_maps_configs_and_protocols(self, tmp_path: Path) -> None:
        cfg = _make_fake_config(protocols=[FakeProtocol.Companion, FakeProtocol.AirPlay, FakeProtocol.Companion])
        atv = _make_fake_atv()
        fake_pyatv = _make_fake_pyatv(cfg, atv)
        backend = PyATVBackend(
            credentials_path=tmp_path / "creds.json",
            pyatv_module=fake_pyatv,
            keepalive_interval=0,
        )

        devices = await backend.scan(timeout=2.0)
        assert len(devices) == 1
        dev = devices[0]
        assert dev.id == "AA:BB:CC:DD:EE:FF"
        assert dev.name == "Living Room ATV"
        assert dev.address == "192.168.1.99"
        assert dev.os_version == "27.2"
        assert dev.protocols == ["companion", "airplay"]
        assert dev.paired is False


class TestPyATVPairingAndCredentials:
    async def test_pairing_flow_persists_credentials_and_loads_on_restart(
        self, tmp_path: Path
    ) -> None:
        creds_path = tmp_path / "creds.json"
        cfg = _make_fake_config()
        atv = _make_fake_atv()
        fake_pyatv = _make_fake_pyatv(cfg, atv)
        backend = PyATVBackend(
            credentials_path=creds_path,
            pyatv_module=fake_pyatv,
            keepalive_interval=0,
        )

        start = await backend.start_pairing("AA:BB:CC:DD:EE:FF")
        assert start.protocol == "companion"
        assert start.status == "awaiting_pin"
        assert start.pin_required is True
        fake_pyatv.pair.assert_awaited_once()
        fake_pyatv._pairing.begin.assert_awaited_once()

        dev = await backend.finish_pairing("AA:BB:CC:DD:EE:FF", "4321")
        assert dev.paired is True
        fake_pyatv._pairing.pin.assert_called_once_with(4321)
        fake_pyatv._pairing.finish.assert_awaited_once()
        fake_pyatv._pairing.close.assert_awaited_once()

        saved = json.loads(creds_path.read_text(encoding="utf-8"))
        assert saved["AA:BB:CC:DD:EE:FF"]["companion"] == "cred-token-xyz"

        # New instance loads saved credentials and marks device paired on scan + applies on connect
        backend2 = PyATVBackend(
            credentials_path=creds_path,
            pyatv_module=fake_pyatv,
            keepalive_interval=0,
        )
        devices2 = await backend2.scan()
        assert devices2[0].paired is True

        state = await backend2.connect("AA:BB:CC:DD:EE:FF")
        assert state.connected is True
        cfg.set_credentials.assert_called_with(FakeProtocol.Companion, "cred-token-xyz")
        await backend2.disconnect()

    async def test_pairing_selects_explicit_airplay_or_fallback_protocol(
        self, tmp_path: Path
    ) -> None:
        cfg = _make_fake_config(protocols=[FakeProtocol.AirPlay])
        atv = _make_fake_atv()
        fake_pyatv = _make_fake_pyatv(cfg, atv)
        backend = PyATVBackend(
            credentials_path=tmp_path / "creds.json",
            pyatv_module=fake_pyatv,
            keepalive_interval=0,
        )

        start = await backend.start_pairing("AA:BB:CC:DD:EE:FF")
        assert start.protocol == "airplay"
        assert fake_pyatv.pair.call_args.args[1] == FakeProtocol.AirPlay

        # Explicit protocol override
        start2 = await backend.start_pairing("AA:BB:CC:DD:EE:FF", protocol="companion")
        assert start2.protocol == "companion"
        assert fake_pyatv.pair.call_args.args[1] == FakeProtocol.Companion

    async def test_pairing_errors_and_rejected_pin(self, tmp_path: Path) -> None:
        cfg = _make_fake_config()
        atv = _make_fake_atv()
        fake_pyatv = _make_fake_pyatv(cfg, atv)
        fake_pyatv.scan = AsyncMock(return_value=[])
        backend = PyATVBackend(
            credentials_path=tmp_path / "creds.json",
            pyatv_module=fake_pyatv,
            keepalive_interval=0,
        )

        with pytest.raises(DeviceNotFoundError):
            await backend.start_pairing("missing-id")

        with pytest.raises(PairingError, match="No active pairing session"):
            await backend.finish_pairing("AA:BB:CC:DD:EE:FF", "1234")

        fake_pyatv.scan = AsyncMock(return_value=[cfg])
        fake_pyatv._pairing.has_paired = False
        await backend.start_pairing("AA:BB:CC:DD:EE:FF")
        with pytest.raises(PairingError, match="rejected"):
            await backend.finish_pairing("AA:BB:CC:DD:EE:FF", "0000")
        fake_pyatv._pairing.close.assert_awaited_once()


class TestPyATVCommandsAppsAndErrors:
    async def test_disconnected_guards(self, tmp_path: Path) -> None:
        cfg = _make_fake_config()
        atv = _make_fake_atv()
        fake_pyatv = _make_fake_pyatv(cfg, atv)
        backend = PyATVBackend(
            credentials_path=tmp_path / "creds.json",
            pyatv_module=fake_pyatv,
            keepalive_interval=0,
        )
        with pytest.raises(NotConnectedError):
            await backend.send_command(CommandName.UP)
        with pytest.raises(NotConnectedError):
            await backend.send_text("abc")
        with pytest.raises(NotConnectedError):
            await backend.list_apps()
        with pytest.raises(NotConnectedError):
            await backend.launch_app("com.netflix.Netflix")

    async def test_command_dispatch_mapping_and_metadata_refresh(
        self, tmp_path: Path
    ) -> None:
        cfg = _make_fake_config()
        atv = _make_fake_atv()
        fake_pyatv = _make_fake_pyatv(cfg, atv)
        backend = PyATVBackend(
            credentials_path=tmp_path / "creds.json",
            pyatv_module=fake_pyatv,
            keepalive_interval=0,
        )

        state = await backend.connect("AA:BB:CC:DD:EE:FF")
        assert state.connected is True
        assert state.power_state == "on"
        assert state.volume == 65
        assert state.now_playing.title == "Silo"
        assert state.now_playing.playback_state == "playing"
        assert state.now_playing.media_type == "tv"

        await backend.send_command(CommandName.SELECT, action="double_tap")
        atv.remote_control.select.mock.assert_awaited_with(
            action=FakeInputAction.DoubleTap
        )

        await backend.send_command(CommandName.VOLUME_UP)
        atv.audio.volume_up.assert_awaited_once()

        await backend.send_command(CommandName.VOLUME_DOWN)
        atv.audio.volume_down.assert_awaited_once()

        await backend.send_command(CommandName.TURN_OFF)
        atv.power.turn_off.assert_awaited_once()

        await backend.send_command(CommandName.TURN_ON)
        atv.power.turn_on.assert_awaited_once()

        # Screensaver falls back to home(action=Hold) when rc.screensaver is absent
        await backend.send_command(CommandName.SCREENSAVER)
        atv.remote_control.home.mock.assert_awaited_with(
            action=FakeInputAction.Hold
        )

        # Audio volume falls back to remote_control when audio interface is absent
        atv.audio = None
        atv.remote_control.volume_up = AsyncMock()
        await backend.send_command(CommandName.VOLUME_UP)
        atv.remote_control.volume_up.assert_awaited_once()

        await backend.disconnect()
        atv.close.assert_called_once()
        disconnected_state = await backend.get_state()
        assert disconnected_state.connected is False

    async def test_text_apps_and_error_wrapping(self, tmp_path: Path) -> None:
        cfg = _make_fake_config()
        atv = _make_fake_atv()
        fake_pyatv = _make_fake_pyatv(cfg, atv)
        backend = PyATVBackend(
            credentials_path=tmp_path / "creds.json",
            pyatv_module=fake_pyatv,
            keepalive_interval=0,
        )
        await backend.connect("AA:BB:CC:DD:EE:FF")

        s1 = await backend.send_text("hello")
        atv.keyboard.text_append.assert_awaited_with("hello")
        assert s1.text_history == ["hello"]

        s2 = await backend.send_text("fresh", clear_existing=True)
        atv.keyboard.text_set.assert_awaited_with("fresh")
        assert s2.text_history == ["fresh"]

        apps = await backend.list_apps()
        assert [a.id for a in apps] == ["com.apple.TVWatchList", "com.netflix.Netflix"]

        launched = await backend.launch_app("com.netflix.Netflix")
        atv.apps.launch_app.assert_awaited_with("com.netflix.Netflix")
        assert launched.active_app is not None
        assert launched.active_app.name == "Netflix"

        # Error wrapping when pyatv raises at runtime
        atv.remote_control.up.mock.side_effect = RuntimeError("connection dropped")
        with pytest.raises(CommandError, match="Command 'up' failed"):
            await backend.send_command(CommandName.UP)

        atv.power = None
        with pytest.raises(CommandError, match="Power interface unavailable"):
            await backend.send_command(CommandName.TURN_ON)

        atv.keyboard = None
        with pytest.raises(CommandError, match="Keyboard interface unavailable"):
            await backend.send_text("test")

        atv.apps.app_list.side_effect = RuntimeError("apps timeout")
        with pytest.raises(CommandError, match="Failed to list apps"):
            await backend.list_apps()

        atv.apps.launch_app.side_effect = RuntimeError("launch error")
        with pytest.raises(CommandError, match="Failed to launch app"):
            await backend.launch_app("com.netflix.Netflix")

        await backend.disconnect()

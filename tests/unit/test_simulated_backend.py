"""Unit tests for SimulatedAppleTVBackend in backend/controller.py."""

from __future__ import annotations

import pytest

from backend.controller import (
    AppNotFoundError,
    DeviceNotFoundError,
    NotConnectedError,
    PairingError,
    SimulatedAppleTVBackend,
)
from backend.models import CommandName, ControllerState


class TestDiscoveryAndPairing:
    async def test_scan_returns_simulated_devices(
        self, sim_backend: SimulatedAppleTVBackend
    ) -> None:
        assert sim_backend.mode == "simulated"
        devices = await sim_backend.scan(timeout=0.5)
        ids = {d.id for d in devices}
        assert {"sim-living-room-atv", "sim-bedroom-atv"} <= ids
        living_room = next(d for d in devices if d.id == "sim-living-room-atv")
        assert living_room.name == "Living Room Apple TV"
        assert living_room.os_version == "27.2"
        assert living_room.paired is False
        assert living_room.connected is False

    async def test_pairing_requires_known_device_and_supported_protocol(
        self, sim_backend: SimulatedAppleTVBackend
    ) -> None:
        with pytest.raises(DeviceNotFoundError):
            await sim_backend.start_pairing("unknown-device")

        with pytest.raises(PairingError):
            await sim_backend.start_pairing("sim-living-room-atv", protocol="dmap")

    async def test_pairing_finish_guards_and_valid_pin(
        self, sim_backend: SimulatedAppleTVBackend
    ) -> None:
        with pytest.raises(DeviceNotFoundError):
            await sim_backend.finish_pairing("unknown-device", "1234")

        with pytest.raises(PairingError, match="not been started"):
            await sim_backend.finish_pairing("sim-living-room-atv", "1234")

        start = await sim_backend.start_pairing("sim-living-room-atv", protocol="airplay")
        assert start.status == "awaiting_pin"
        assert start.protocol == "airplay"
        assert start.pin_required is True

        with pytest.raises(PairingError, match="Invalid PIN"):
            await sim_backend.finish_pairing("sim-living-room-atv", "9999")

        paired_dev = await sim_backend.finish_pairing("sim-living-room-atv", "1234")
        assert paired_dev.paired is True

        devices = await sim_backend.scan()
        scanned_dev = next(d for d in devices if d.id == "sim-living-room-atv")
        assert scanned_dev.paired is True


class TestConnectionLifecycle:
    async def test_connect_guards_and_disconnect(
        self, sim_backend: SimulatedAppleTVBackend
    ) -> None:
        with pytest.raises(DeviceNotFoundError):
            await sim_backend.connect("missing-device")

        with pytest.raises(PairingError, match="paired"):
            await sim_backend.connect("sim-living-room-atv")

        await sim_backend.start_pairing("sim-living-room-atv")
        await sim_backend.finish_pairing("sim-living-room-atv", "1234")

        state = await sim_backend.connect("sim-living-room-atv")
        assert state.connected is True
        assert state.device is not None
        assert state.device.id == "sim-living-room-atv"
        assert state.device.connected is True
        assert state.power_state == "on"
        assert state.active_app is not None
        assert state.active_app.id == "com.apple.TVWatchList"
        assert state.now_playing.app_name == "Apple TV+"

        disconnected = await sim_backend.disconnect()
        assert disconnected.connected is False
        assert disconnected.device is None
        assert disconnected.power_state == "unknown"

    async def test_operations_require_active_connection(
        self, sim_backend: SimulatedAppleTVBackend
    ) -> None:
        with pytest.raises(NotConnectedError):
            await sim_backend.send_command(CommandName.HOME)
        with pytest.raises(NotConnectedError):
            await sim_backend.send_text("hello")
        with pytest.raises(NotConnectedError):
            await sim_backend.list_apps()
        with pytest.raises(NotConnectedError):
            await sim_backend.launch_app("com.netflix.Netflix")


class TestCommandsTextAndApps:
    async def test_navigation_and_home_commands(
        self, connected_sim_backend: SimulatedAppleTVBackend
    ) -> None:
        s = await connected_sim_backend.send_command(CommandName.DOWN)
        assert s.focus_index == 1
        s = await connected_sim_backend.send_command(CommandName.RIGHT)
        assert s.focus_index == 2
        s = await connected_sim_backend.send_command(CommandName.LEFT)
        assert s.focus_index == 1
        s = await connected_sim_backend.send_command(CommandName.UP)
        assert s.focus_index == 0
        # Clamped at 0
        s = await connected_sim_backend.send_command(CommandName.UP)
        assert s.focus_index == 0
        s = await connected_sim_backend.send_command(CommandName.DOWN)
        s = await connected_sim_backend.send_command(CommandName.MENU)
        assert s.focus_index == 0

        s = await connected_sim_backend.send_command(CommandName.DOWN)
        assert s.focus_index == 1
        s = await connected_sim_backend.send_command(CommandName.HOME)
        assert s.focus_index == 0
        assert s.active_app is None
        assert s.now_playing.playback_state == "idle"
        assert s.last_command == CommandName.HOME

        s = await connected_sim_backend.send_command(CommandName.TOP_MENU)
        assert s.power_state == "on"
        assert s.active_app is None

    async def test_playback_and_skip_commands(
        self, connected_sim_backend: SimulatedAppleTVBackend
    ) -> None:
        s = await connected_sim_backend.send_command(CommandName.PAUSE)
        assert s.now_playing.playback_state == "paused"

        s = await connected_sim_backend.send_command(CommandName.PLAY_PAUSE)
        assert s.now_playing.playback_state == "playing"

        s = await connected_sim_backend.send_command(CommandName.PLAY_PAUSE)
        assert s.now_playing.playback_state == "paused"

        s = await connected_sim_backend.send_command(CommandName.PLAY)
        assert s.now_playing.playback_state == "playing"

        initial_pos = s.now_playing.position
        s = await connected_sim_backend.send_command(CommandName.SKIP_FORWARD)
        assert s.now_playing.position == initial_pos + 15

        s = await connected_sim_backend.send_command(CommandName.SKIP_BACKWARD)
        assert s.now_playing.position == initial_pos

        # Skip backward floors at 0
        for _ in range(40):
            s = await connected_sim_backend.send_command(CommandName.SKIP_BACKWARD)
        assert s.now_playing.position == 0

        s = await connected_sim_backend.send_command(CommandName.NEXT)
        assert s.now_playing.position == 0
        assert s.now_playing.title is not None and s.now_playing.title.endswith("(Next)")

        s = await connected_sim_backend.send_command(CommandName.PREVIOUS)
        assert s.now_playing.title is not None and "(Next)" not in s.now_playing.title

    async def test_volume_bounds_and_power_and_screensaver(
        self, connected_sim_backend: SimulatedAppleTVBackend
    ) -> None:
        for _ in range(15):
            s = await connected_sim_backend.send_command(CommandName.VOLUME_UP)
        assert s.volume == 100

        for _ in range(25):
            s = await connected_sim_backend.send_command(CommandName.VOLUME_DOWN)
        assert s.volume == 0

        s = await connected_sim_backend.send_command(CommandName.TURN_OFF)
        assert s.power_state == "off"
        assert s.now_playing.playback_state == "idle"

        # SELECT wakes device up when off
        s = await connected_sim_backend.send_command(CommandName.SELECT)
        assert s.power_state == "on"

        s = await connected_sim_backend.send_command(CommandName.TURN_OFF)
        s = await connected_sim_backend.send_command(CommandName.TURN_ON)
        assert s.power_state == "on"

        s = await connected_sim_backend.send_command(CommandName.SCREENSAVER)
        assert s.power_state == "on"
        assert s.now_playing.app_name == "Screensaver"
        assert s.now_playing.playback_state == "playing"

    async def test_text_input_append_and_clear(
        self, connected_sim_backend: SimulatedAppleTVBackend
    ) -> None:
        s1 = await connected_sim_backend.send_text("Severance")
        assert s1.text_history == ["Severance"]

        s2 = await connected_sim_backend.send_text("Season 2")
        assert s2.text_history == ["Severance", "Season 2"]

        s3 = await connected_sim_backend.send_text("New Search", clear_existing=True)
        assert s3.text_history == ["New Search"]

    async def test_list_and_launch_apps(
        self, connected_sim_backend: SimulatedAppleTVBackend
    ) -> None:
        apps = await connected_sim_backend.list_apps()
        assert len(apps) == 6
        assert {a.name for a in apps} == {
            "Apple TV+",
            "YouTube",
            "Netflix",
            "Prime Video",
            "Spotify",
            "Settings",
        }

        state = await connected_sim_backend.launch_app("com.spotify.client")
        assert state.active_app is not None
        assert state.active_app.id == "com.spotify.client"
        assert state.active_app.active is True
        assert state.now_playing.app_name == "Spotify"
        assert state.now_playing.media_type == "music"

        updated_apps = await connected_sim_backend.list_apps()
        active_apps = [a.id for a in updated_apps if a.active]
        assert active_apps == ["com.spotify.client"]

        with pytest.raises(AppNotFoundError):
            await connected_sim_backend.launch_app("com.unknown.App")


class TestSubscribers:
    async def test_sync_and_async_subscribers_and_unsubscribe(
        self, sim_backend: SimulatedAppleTVBackend
    ) -> None:
        sync_events: list[ControllerState] = []
        async_events: list[ControllerState] = []

        def sync_cb(st: ControllerState) -> None:
            sync_events.append(st)

        async def async_cb(st: ControllerState) -> None:
            async_events.append(st)

        unsub_sync = sim_backend.subscribe(sync_cb)
        unsub_async = sim_backend.subscribe(async_cb)

        await sim_backend.start_pairing("sim-living-room-atv")
        await sim_backend.finish_pairing("sim-living-room-atv", "1234")
        await sim_backend.connect("sim-living-room-atv")
        await sim_backend.send_command(CommandName.VOLUME_UP)

        assert len(sync_events) == 3
        assert len(async_events) == 3
        assert sync_events[-1].volume == 55

        unsub_sync()
        await sim_backend.send_command(CommandName.VOLUME_UP)
        assert len(sync_events) == 3
        assert len(async_events) == 4

        unsub_async()
        await sim_backend.send_command(CommandName.VOLUME_UP)
        assert len(async_events) == 4

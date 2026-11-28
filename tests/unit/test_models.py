"""Unit tests for Pydantic v2 schemas and enums in backend/models.py."""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from backend.models import (
    AppInfo,
    AppLaunchRequest,
    CommandName,
    CommandRequest,
    ControllerState,
    DeviceInfo,
    ModeSwitchRequest,
    NowPlayingState,
    PairingFinishRequest,
    PairingStartResponse,
    TextInputRequest,
)


class TestCommandNameEnum:
    def test_expected_commands_exist_and_serialize_as_strings(self) -> None:
        expected = {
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
            "volume_up",
            "volume_down",
            "turn_on",
            "turn_off",
            "screensaver",
        }
        actual = {cmd.value for cmd in CommandName}
        assert actual == expected
        assert CommandName.PLAY_PAUSE == "play_pause"
        assert CommandName("select") is CommandName.SELECT


class TestDeviceInfo:
    def test_defaults_and_serialization(self) -> None:
        device = DeviceInfo(id="atv-1", name="Living Room", address="192.168.1.10")
        assert device.model == "Apple TV 4K"
        assert device.os_version == "27.2"
        assert device.paired is False
        assert device.connected is False
        assert device.protocols == ["companion", "airplay"]
        assert device.requires_pin is True

        dumped = device.model_dump()
        assert dumped["id"] == "atv-1"
        assert dumped["protocols"] == ["companion", "airplay"]

    def test_protocol_list_is_not_shared_across_instances(self) -> None:
        d1 = DeviceInfo(id="a", name="A", address="10.0.0.1")
        d2 = DeviceInfo(id="b", name="B", address="10.0.0.2")
        d1.protocols.append("mrp")
        assert d2.protocols == ["companion", "airplay"]

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"id": "", "name": "TV", "address": "10.0.0.1"},
            {"id": "1", "name": "", "address": "10.0.0.1"},
            {"id": "1", "name": "TV", "address": ""},
        ],
    )
    def test_empty_required_fields_rejected(self, kwargs: dict[str, str]) -> None:
        with pytest.raises(ValidationError):
            DeviceInfo(**kwargs)


class TestPairingModels:
    def test_pairing_start_response_defaults_and_status_literal(self) -> None:
        resp = PairingStartResponse(device_id="atv-1")
        assert resp.status == "awaiting_pin"
        assert resp.protocol == "companion"
        assert resp.pin_required is True
        assert resp.message == ""

        with pytest.raises(ValidationError):
            PairingStartResponse(device_id="atv-1", status="invalid_status")  # type: ignore[arg-type]

    @pytest.mark.parametrize("pin", ["1234", "0000", "123456", "12345678", " 1234 "])
    def test_pairing_finish_accepts_valid_numeric_pins(self, pin: str) -> None:
        req = PairingFinishRequest(pin=pin)
        assert req.pin == pin.strip()

    @pytest.mark.parametrize("pin", ["", "123", "123456789", "abcd", "12a4", "12 34"])
    def test_pairing_finish_rejects_invalid_pins(self, pin: str) -> None:
        with pytest.raises(ValidationError):
            PairingFinishRequest(pin=pin)


class TestCommandAndTextRequests:
    def test_command_request_defaults_and_validation(self) -> None:
        req = CommandRequest(command=CommandName.HOME)
        assert req.command is CommandName.HOME
        assert req.action == "single_tap"

        for action in ("single_tap", "double_tap", "hold"):
            valid = CommandRequest(command="select", action=action)  # type: ignore[arg-type]
            assert valid.action == action

        with pytest.raises(ValidationError):
            CommandRequest(command="unknown_button")  # type: ignore[arg-type]

        with pytest.raises(ValidationError):
            CommandRequest(command=CommandName.UP, action="triple_tap")  # type: ignore[arg-type]

    def test_text_input_request_validation(self) -> None:
        req = TextInputRequest(text="Severance")
        assert req.text == "Severance"
        assert req.clear_existing is False

        req_clear = TextInputRequest(text="Search query", clear_existing=True)
        assert req_clear.clear_existing is True

        with pytest.raises(ValidationError):
            TextInputRequest(text="")

        with pytest.raises(ValidationError):
            TextInputRequest(text="x" * 1025)


class TestAppAndStateModels:
    def test_app_info_and_launch_request(self) -> None:
        app = AppInfo(id="com.netflix.Netflix", name="Netflix")
        assert app.active is False

        launch = AppLaunchRequest(app_id="com.netflix.Netflix")
        assert launch.app_id == "com.netflix.Netflix"

        with pytest.raises(ValidationError):
            AppInfo(id="", name="Netflix")
        with pytest.raises(ValidationError):
            AppLaunchRequest(app_id="")

    def test_now_playing_state_defaults_and_bounds(self) -> None:
        np_state = NowPlayingState()
        assert np_state.title is None
        assert np_state.media_type == "unknown"
        assert np_state.playback_state == "idle"
        assert np_state.position == 0
        assert np_state.duration == 0

        with pytest.raises(ValidationError):
            NowPlayingState(position=-1)
        with pytest.raises(ValidationError):
            NowPlayingState(duration=-5)
        with pytest.raises(ValidationError):
            NowPlayingState(playback_state="buffering")  # type: ignore[arg-type]

    def test_controller_state_defaults_and_json_round_trip(self) -> None:
        state = ControllerState()
        assert state.mode == "simulated"
        assert state.connected is False
        assert state.device is None
        assert state.power_state == "unknown"
        assert state.volume == 50
        assert state.focus_index == 0
        assert state.text_history == []
        assert isinstance(state.updated_at, datetime)

        json_str = state.model_dump_json()
        restored = ControllerState.model_validate_json(json_str)
        assert restored.mode == state.mode
        assert restored.volume == 50
        assert restored.now_playing.playback_state == "idle"

        with pytest.raises(ValidationError):
            ControllerState(volume=-1)
        with pytest.raises(ValidationError):
            ControllerState(volume=101)
        with pytest.raises(ValidationError):
            ControllerState(focus_index=-1)

    def test_mode_switch_request(self) -> None:
        assert ModeSwitchRequest(mode="simulated").mode == "simulated"
        assert ModeSwitchRequest(mode="pyatv").mode == "pyatv"
        with pytest.raises(ValidationError):
            ModeSwitchRequest(mode="mock")  # type: ignore[arg-type]

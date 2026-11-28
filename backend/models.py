"""Pydantic v2 schemas and enums for the Apple TV Controller."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class CommandName(str, Enum):
    """Supported Apple TV remote control commands."""

    UP = "up"
    DOWN = "down"
    LEFT = "left"
    RIGHT = "right"
    SELECT = "select"
    MENU = "menu"
    HOME = "home"
    TOP_MENU = "top_menu"
    PLAY = "play"
    PAUSE = "pause"
    PLAY_PAUSE = "play_pause"
    NEXT = "next"
    PREVIOUS = "previous"
    SKIP_FORWARD = "skip_forward"
    SKIP_BACKWARD = "skip_backward"
    VOLUME_UP = "volume_up"
    VOLUME_DOWN = "volume_down"
    TURN_ON = "turn_on"
    TURN_OFF = "turn_off"
    SCREENSAVER = "screensaver"


class DeviceInfo(BaseModel):
    """Discovered or connected Apple TV device metadata."""

    id: str = Field(..., min_length=1, description="Unique device identifier")
    name: str = Field(..., min_length=1, description="Human-readable device name")
    address: str = Field(..., min_length=1, description="IP address or hostname")
    model: str = Field(default="Apple TV 4K", description="Hardware model")
    os_version: str = Field(default="27.2", description="tvOS version string")
    paired: bool = Field(default=False, description="Whether credentials are paired")
    connected: bool = Field(default=False, description="Whether currently connected")
    protocols: list[str] = Field(
        default_factory=lambda: ["companion", "airplay"],
        description="Supported control protocols",
    )
    requires_pin: bool = Field(default=True, description="Whether pairing needs a PIN")


class PairingStartResponse(BaseModel):
    """Response returned when pairing begins on a device."""

    device_id: str
    status: Literal["awaiting_pin", "already_paired", "paired"] = "awaiting_pin"
    protocol: str = "companion"
    pin_required: bool = True
    message: str = ""


class PairingFinishRequest(BaseModel):
    """Payload to complete PIN-based pairing."""

    pin: str = Field(..., min_length=4, max_length=8, description="4-8 digit PIN shown on TV")

    @field_validator("pin")
    @classmethod
    def validate_pin_digits(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped.isdigit() or not (4 <= len(stripped) <= 8):
            raise ValueError("PIN must be 4 to 8 numeric digits")
        return stripped


class CommandRequest(BaseModel):
    """Payload to trigger a remote control command."""

    command: CommandName
    action: Literal["single_tap", "double_tap", "hold"] = "single_tap"


class TextInputRequest(BaseModel):
    """Payload to enter text into an active Apple TV text field."""

    text: str = Field(..., min_length=1, max_length=1024)
    clear_existing: bool = False

    @field_validator("text")
    @classmethod
    def validate_non_empty_text(cls, value: str) -> str:
        if not value:
            raise ValueError("Text input must not be empty")
        return value


class AppInfo(BaseModel):
    """Installed tvOS application metadata."""

    id: str = Field(..., min_length=1, description="Bundle identifier")
    name: str = Field(..., min_length=1, description="Display name")
    active: bool = Field(default=False, description="Whether the app is currently active")


class AppLaunchRequest(BaseModel):
    """Payload to launch an installed app on Apple TV."""

    app_id: str = Field(..., min_length=1, description="Target app bundle identifier")


class NowPlayingState(BaseModel):
    """Current media playback metadata."""

    title: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    app_name: Optional[str] = None
    media_type: Literal["video", "music", "tv", "unknown"] = "unknown"
    playback_state: Literal["playing", "paused", "stopped", "idle"] = "idle"
    position: int = Field(default=0, ge=0)
    duration: int = Field(default=0, ge=0)
    artwork_url: Optional[str] = None


class ControllerState(BaseModel):
    """Full live state snapshot of the Apple TV controller."""

    mode: Literal["simulated", "pyatv"] = "simulated"
    connected: bool = False
    device: Optional[DeviceInfo] = None
    power_state: Literal["on", "off", "unknown"] = "unknown"
    volume: int = Field(default=50, ge=0, le=100)
    muted: bool = False
    active_app: Optional[AppInfo] = None
    focus_index: int = Field(default=0, ge=0)
    now_playing: NowPlayingState = Field(default_factory=NowPlayingState)
    last_command: Optional[CommandName] = None
    text_history: list[str] = Field(default_factory=list)
    paired_protocols: list[str] = Field(default_factory=list)
    needs_airplay_pairing: bool = False
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ModeSwitchRequest(BaseModel):
    """Request to switch between simulated and real pyatv backends."""

    mode: Literal["simulated", "pyatv"]

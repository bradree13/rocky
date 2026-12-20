"""Shared Pydantic v2 response models for Rocky Bridge MCP servers."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DeviceStatus(BaseModel):
    """Health and foreground telemetry for a connected Android device."""

    serial: str
    model: str
    android_version: str
    screen_on: bool
    locked: bool
    screen_width: int = 0
    screen_height: int = 0
    clock_format: Literal["12h", "24h", "unknown"] = "unknown"
    app_installed: bool
    current_package: str | None = None
    current_activity: str | None = None
    detected_screen: str = "unknown"
    signed_in_user: str | None = None
    active_lease_owner: str | None = None


class LoginResult(BaseModel):
    """Structured result returned by login() and submit_verification_code()."""

    status: Literal[
        "logged_in",
        "already_logged_in",
        "awaiting_verification_code",
        "device_locked",
        "manual_action_required",
        "error",
    ]
    message: str
    detected_screen: str
    user: str | None = None
    signed_in_user: str | None = None
    otp_source: str | None = None
    available_tabs: list[str] = Field(default_factory=list)
    recovery_hint: str | None = None


class NavigationResult(BaseModel):
    """Result of navigating to a target sub-app or screen."""

    status: Literal["ok", "device_locked", "error"]
    message: str
    detected_screen: str
    signed_in_user: str | None = None
    available_tabs: list[str] = Field(default_factory=list)
    recovery_hint: str | None = None


class ActionableError(BaseModel):
    """Standard domain failure payload returned via CallToolResult(isError=True)."""

    error_code: str
    message: str
    recovery_hint: str
    detected_screen: str | None = None

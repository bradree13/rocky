"""Unified local Identity, OTP Channel, Device, and App Binding registry.

Stored outside git at ~/.config/rocky/config.yaml so users define their profiles and
email/SMS OTP sources once and reuse them across every app in rocky/library/.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from .secrets import DEFAULT_ROCKY_DIR, SecretStore

DEFAULT_CONFIG_PATH = DEFAULT_ROCKY_DIR / "config.yaml"
DEFAULT_USER_LIBRARY_DIR = DEFAULT_ROCKY_DIR / "library"


class OtpChannelConfig(BaseModel):
    """Named authentication code source defined once and referenced by identities/apps."""

    type: Literal[
        "tablet_app",
        "gmail_oauth",
        "rocky_bridge_sms",
        "google_voice_mcp",
        "android_notification",
        "totp",
        "manual",
    ]
    email: str | None = None
    token_path: str | None = None
    helper_package: str | None = None
    bridge: str = "google-voice"
    device_serial: str | None = None
    supports_24h_clock: bool = True
    secret_ref: str | None = None
    mcp_command: str | None = None
    mcp_args: list[str] = Field(default_factory=list)
    mcp_env: dict[str, str] = Field(default_factory=dict)


class IdentityConfig(BaseModel):
    """Reusable personal or household user profile."""

    display_name: str
    full_name: str | None = None
    username: str | None = None
    email: str | None = None
    phone: str | None = None
    default_email_otp: str | None = None
    default_sms_otp: str | None = None


class DeviceConfig(BaseModel):
    """Named Android tablet/phone attached to the workstation or mini PC."""

    serial: str
    role: str = "default"
    label: str | None = None


class AppBindingConfig(BaseModel):
    """Per-app runtime binding keyed by Android APK package name (with user-defined MCP server name)."""

    mcp_name: str | None = None
    package_name: str | None = None
    identity: str | None = None
    username: str | None = None
    email: str | None = None
    display_name: str | None = None
    password_ref: str | None = None
    otp_channel: str | None = None
    device: str | None = None
    device_serial: str | None = None
    ui_timeout_seconds: float | None = None
    otp_timeout_seconds: int | None = None
    defaults: dict[str, Any] = Field(default_factory=dict)


class RockyUserConfig(BaseModel):
    """Root schema for ~/.config/rocky/config.yaml."""

    schema_version: str = "1.0"
    otp_channels: dict[str, OtpChannelConfig] = Field(default_factory=dict)
    identities: dict[str, IdentityConfig] = Field(default_factory=dict)
    devices: dict[str, DeviceConfig] = Field(default_factory=dict)
    apps: dict[str, AppBindingConfig] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> RockyUserConfig:
        env_path = os.environ.get("ROCKY_CONFIG_PATH")
        resolved = path or (Path(env_path).expanduser() if env_path else DEFAULT_CONFIG_PATH)
        if not resolved.is_file():
            return cls()
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return cls()
        return cls.model_validate(raw)

    def save(self, path: Path | None = None) -> Path:
        resolved = (path or DEFAULT_CONFIG_PATH).expanduser()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(resolved.parent, 0o700)
        except OSError:
            pass
        payload = yaml.safe_dump(
            self.model_dump(exclude_none=True),
            sort_keys=False,
            allow_unicode=False,
        )
        tmp = resolved.with_suffix(".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, resolved)
        return resolved


@dataclass(frozen=True)
class ResolvedAppRuntime:
    """Merged runtime settings for a specific library bridge."""

    app_slug: str
    package_name: str
    identity_name: str | None = None
    display_name: str | None = None
    username: str | None = None
    email: str | None = None
    password: str | None = field(default=None, repr=False)
    otp_channel_name: str | None = None
    otp_channel: OtpChannelConfig | None = None
    device_serial: str | None = None
    ui_timeout_seconds: float = 20.0
    otp_timeout_seconds: int = 120
    defaults: dict[str, Any] = field(default_factory=dict)


def resolve_app_runtime(
    *,
    app_slug: str,
    package_name: str,
    preferred_otp_kind: Literal["email", "sms", "none"] = "none",
    user_config: RockyUserConfig | None = None,
    secret_store: SecretStore | None = None,
    env_prefix: str | None = None,
) -> ResolvedAppRuntime:
    """Merge shared identity, OTP channel, device serial, secrets, and env overrides."""
    cfg = user_config or RockyUserConfig.load()
    secrets = secret_store or SecretStore()
    binding = cfg.apps.get(package_name) or cfg.apps.get(app_slug)
    if binding is None:
        binding = next(
            (b for b in cfg.apps.values() if b.mcp_name == app_slug or (package_name and b.package_name == package_name)),
            AppBindingConfig(),
        )

    identity_name = binding.identity
    if identity_name is None and len(cfg.identities) == 1:
        identity_name = next(iter(cfg.identities))
    identity = cfg.identities.get(identity_name) if identity_name else None

    display_name = binding.display_name or (identity.display_name if identity else None)
    email = binding.email or (identity.email if identity else None)
    username = binding.username or (identity.username if identity else None) or email

    password = secrets.resolve(binding.password_ref) if binding.password_ref else None

    # Resolve OTP channel
    otp_channel_name = binding.otp_channel
    if otp_channel_name is None and identity is not None:
        if preferred_otp_kind == "email":
            otp_channel_name = identity.default_email_otp
        elif preferred_otp_kind == "sms":
            otp_channel_name = identity.default_sms_otp
    otp_channel = cfg.otp_channels.get(otp_channel_name) if otp_channel_name else None

    # Resolve device serial
    serial = binding.device_serial
    if not serial and binding.device and binding.device in cfg.devices:
        serial = cfg.devices[binding.device].serial
    if not serial:
        for dev in cfg.devices.values():
            if dev.role == "default":
                serial = dev.serial
                break

    ui_timeout = binding.ui_timeout_seconds or 20.0
    otp_timeout = binding.otp_timeout_seconds or 120
    defaults = dict(binding.defaults)

    # Optional environment overrides (maintains backwards compatibility with legacy env vars)
    prefixes = [f"ROCKY_{app_slug.upper().replace('-', '_')}"]
    if env_prefix:
        prefixes.append(env_prefix.upper())
    for pfx in prefixes:
        serial = os.environ.get(f"{pfx}_ANDROID_SERIAL") or serial
        username = os.environ.get(f"{pfx}_USERNAME") or username
        email = os.environ.get(f"{pfx}_EMAIL") or email
        password = os.environ.get(f"{pfx}_PASSWORD") or password
        display_name = os.environ.get(f"{pfx}_USER") or display_name
        if os.environ.get(f"{pfx}_UI_TIMEOUT"):
            ui_timeout = float(os.environ[f"{pfx}_UI_TIMEOUT"])
        if os.environ.get(f"{pfx}_OTP_TIMEOUT"):
            otp_timeout = int(os.environ[f"{pfx}_OTP_TIMEOUT"])

    serial = serial or os.environ.get("ANDROID_SERIAL") or None

    return ResolvedAppRuntime(
        app_slug=app_slug,
        package_name=package_name,
        identity_name=identity_name,
        display_name=display_name,
        username=username,
        email=email,
        password=password,
        otp_channel_name=otp_channel_name,
        otp_channel=otp_channel,
        device_serial=serial,
        ui_timeout_seconds=ui_timeout,
        otp_timeout_seconds=otp_timeout,
        defaults=defaults,
    )

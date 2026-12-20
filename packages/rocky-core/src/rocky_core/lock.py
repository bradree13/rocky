"""Per-serial cross-process ADB DeviceLock with re-entrant lease handoff.

Prevents concurrent Gotabot agents from colliding on a shared Android tablet while
allowing nested OTP flows (e.g., amazon-pharmacy -> google-voice) to reuse the
active lease both in-process and across subprocesses via GOTABOT_ADB_LEASE_TOKEN.
"""

from __future__ import annotations

import contextvars
import fcntl
import json
import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

LEASE_TOKEN_ENV = "GOTABOT_ADB_LEASE_TOKEN"
DEFAULT_LOCK_DIR = Path.home() / ".gotabot" / "locks"

_ACTIVE_LEASES: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "rocky_active_adb_leases",
    default={},
)


class DeviceLockTimeoutError(TimeoutError):
    """Raised when an ADB device lease cannot be acquired before timeout."""


@dataclass(frozen=True)
class DeviceLease:
    serial: str
    lease_id: str
    owner: str
    reentrant: bool = False


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _sanitize_serial(serial: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in serial)


class DeviceLock:
    """Cross-process per-serial lease arbitrator with re-entrant token delegation."""

    def __init__(self, serial: str, *, lock_dir: Path | None = None) -> None:
        self.serial = serial
        self.lock_dir = (lock_dir or DEFAULT_LOCK_DIR).expanduser()
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        safe = _sanitize_serial(serial)
        self.lock_path = self.lock_dir / f"adb-{safe}.lock"
        self.meta_path = self.lock_dir / f"adb-{safe}.lease.json"

    def current_meta(self) -> dict[str, object] | None:
        if not self.meta_path.is_file():
            return None
        try:
            data = json.loads(self.meta_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def current_owner(self) -> str | None:
        meta = self.current_meta()
        if not meta:
            return None
        pid = int(meta.get("pid", 0))
        expires_at = float(meta.get("expires_at", 0.0))
        if not _pid_alive(pid) or time.time() > expires_at:
            return None
        owner = meta.get("owner")
        return str(owner) if owner else None

    def _matches_reentrant_token(self, token: str | None) -> bool:
        if not token:
            return False
        meta = self.current_meta()
        if not meta:
            return False
        if meta.get("lease_id") != token:
            return False
        pid = int(meta.get("pid", 0))
        expires_at = float(meta.get("expires_at", 0.0))
        return _pid_alive(pid) and time.time() <= expires_at

    @contextmanager
    def acquire(
        self,
        *,
        owner: str,
        timeout: float = 60.0,
        ttl: float = 180.0,
        poll_interval: float = 0.15,
    ) -> Iterator[DeviceLease]:
        """Acquire exclusive (or re-entrant) ADB lease for this device serial."""
        # 1. In-process re-entrancy (same task/thread already owns serial)
        active = _ACTIVE_LEASES.get()
        if self.serial in active:
            yield DeviceLease(
                serial=self.serial,
                lease_id=active[self.serial],
                owner=owner,
                reentrant=True,
            )
            return

        # 2. Cross-process re-entrancy (child MCP server received GOTABOT_ADB_LEASE_TOKEN)
        inherited_token = os.environ.get(LEASE_TOKEN_ENV)
        if self._matches_reentrant_token(inherited_token):
            assert inherited_token is not None
            new_map = dict(active)
            new_map[self.serial] = inherited_token
            cv_token = _ACTIVE_LEASES.set(new_map)
            try:
                yield DeviceLease(
                    serial=self.serial,
                    lease_id=inherited_token,
                    owner=owner,
                    reentrant=True,
                )
            finally:
                _ACTIVE_LEASES.reset(cv_token)
            return

        # 3. Exclusive POSIX flock acquisition
        deadline = time.monotonic() + timeout
        fh = open(self.lock_path, "a+", encoding="utf-8")
        locked = False
        try:
            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except BlockingIOError:
                    # Check if a prior holder leaked metadata without holding flock (defensive)
                    if time.monotonic() >= deadline:
                        holder = self.current_owner() or "another process"
                        raise DeviceLockTimeoutError(
                            f"Timed out after {timeout:.1f}s waiting for ADB device "
                            f"{self.serial} (currently held by {holder})."
                        )
                    time.sleep(poll_interval)

            lease_id = uuid.uuid4().hex
            meta = {
                "serial": self.serial,
                "lease_id": lease_id,
                "owner": owner,
                "pid": os.getpid(),
                "acquired_at": time.time(),
                "expires_at": time.time() + ttl,
            }
            tmp_meta = self.meta_path.with_suffix(".tmp")
            tmp_meta.write_text(json.dumps(meta), encoding="utf-8")
            os.replace(tmp_meta, self.meta_path)

            new_map = dict(active)
            new_map[self.serial] = lease_id
            cv_token = _ACTIVE_LEASES.set(new_map)
            try:
                yield DeviceLease(
                    serial=self.serial,
                    lease_id=lease_id,
                    owner=owner,
                    reentrant=False,
                )
            finally:
                _ACTIVE_LEASES.reset(cv_token)
                try:
                    if self.meta_path.exists():
                        self.meta_path.unlink()
                except OSError:
                    pass
        finally:
            if locked:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            fh.close()


def active_lease_token(serial: str) -> str | None:
    """Return active lease token for subprocess propagation (if held)."""
    active = _ACTIVE_LEASES.get()
    if serial in active:
        return active[serial]
    return os.environ.get(LEASE_TOKEN_ENV)

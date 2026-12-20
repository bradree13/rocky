"""Cross-platform secret resolver (encrypted local vault, macOS Keychain, env fallback)."""

from __future__ import annotations

import json
import os
import platform
import subprocess
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

DEFAULT_ROCKY_DIR = Path.home() / ".config" / "rocky"
DEFAULT_VAULT_PATH = DEFAULT_ROCKY_DIR / "secrets.enc"
DEFAULT_KEY_PATH = DEFAULT_ROCKY_DIR / ".vault.key"


class SecretResolutionError(RuntimeError):
    """Raised when a secret reference cannot be resolved."""


class LocalEncryptedVault:
    """Headless-Linux & macOS compatible Fernet-encrypted JSON secret store (0600)."""

    def __init__(
        self,
        *,
        vault_path: Path = DEFAULT_VAULT_PATH,
        key_path: Path = DEFAULT_KEY_PATH,
    ) -> None:
        self.vault_path = vault_path.expanduser()
        self.key_path = key_path.expanduser()

    def _ensure_key(self) -> bytes:
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.key_path.parent, 0o700)
        except OSError:
            pass
        if self.key_path.is_file():
            return self.key_path.read_bytes().strip()
        key = Fernet.generate_key()
        self.key_path.write_bytes(key)
        os.chmod(self.key_path, 0o600)
        return key

    def _load_all(self) -> dict[str, str]:
        if not self.vault_path.is_file():
            return {}
        key = self._ensure_key()
        raw = self.vault_path.read_bytes()
        try:
            decrypted = Fernet(key).decrypt(raw)
        except InvalidToken as exc:
            raise SecretResolutionError(
                f"Failed to decrypt Rocky secret vault at {self.vault_path}."
            ) from exc
        data = json.loads(decrypted.decode("utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def _save_all(self, data: dict[str, str]) -> None:
        key = self._ensure_key()
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, sort_keys=True).encode("utf-8")
        token = Fernet(key).encrypt(payload)
        tmp = self.vault_path.with_suffix(".tmp")
        tmp.write_bytes(token)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.vault_path)

    def get(self, name: str) -> str | None:
        return self._load_all().get(name)

    def set(self, name: str, value: str) -> None:
        data = self._load_all()
        data[name] = value
        self._save_all(data)

    def delete(self, name: str) -> bool:
        data = self._load_all()
        if name not in data:
            return False
        del data[name]
        self._save_all(data)
        return True

    def list_keys(self) -> list[str]:
        return sorted(self._load_all().keys())


class SecretStore:
    """Resolves `vault:<key>`, `keychain:<service>/<account>`, or `env:<VAR>` references."""

    def __init__(self, vault: LocalEncryptedVault | None = None) -> None:
        self.vault = vault or LocalEncryptedVault()

    def resolve(self, ref: str | None) -> str | None:
        if not ref:
            return None
        cleaned = ref.strip()
        if cleaned.startswith("env:"):
            var = cleaned[4:].strip()
            return os.environ.get(var) or None
        if cleaned.startswith("vault:"):
            key = cleaned[6:].strip()
            return self.vault.get(key)
        if cleaned.startswith("keychain:"):
            spec = cleaned[9:].strip()
            if "/" not in spec:
                raise SecretResolutionError(
                    f"Invalid keychain reference {ref!r} (expected keychain:<service>/<account>)"
                )
            service, account = spec.split("/", 1)
            return self._get_macos_keychain(service, account)
        # Fallback: treat bare string as env var name if present, else vault key
        if cleaned in os.environ:
            return os.environ.get(cleaned) or None
        return self.vault.get(cleaned)

    def store(self, ref: str, value: str) -> None:
        cleaned = ref.strip()
        if cleaned.startswith("vault:"):
            self.vault.set(cleaned[6:].strip(), value)
            return
        if cleaned.startswith("keychain:"):
            spec = cleaned[9:].strip()
            if "/" not in spec:
                raise SecretResolutionError(
                    f"Invalid keychain reference {ref!r} (expected keychain:<service>/<account>)"
                )
            service, account = spec.split("/", 1)
            self._set_macos_keychain(service, account, value)
            return
        raise SecretResolutionError(
            f"Unsupported writable secret reference {ref!r} (use vault:<key> or keychain:<svc>/<acct>)"
        )

    def _get_macos_keychain(self, service: str, account: str) -> str | None:
        if platform.system() != "Darwin":
            return self.vault.get(f"{service}/{account}")
        proc = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return (proc.stdout or "").rstrip("\r\n") or None

    def _set_macos_keychain(self, service: str, account: str, value: str) -> None:
        if platform.system() != "Darwin":
            self.vault.set(f"{service}/{account}", value)
            return
        proc = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", service, "-a", account, "-w", value],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise SecretResolutionError(
                f"Failed to write macOS Keychain secret ({service}/{account}): {proc.stderr.strip()}"
            )

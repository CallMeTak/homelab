"""Encrypted persistent storage for Pixieset session cookies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

LOG = logging.getLogger("pixieset-mcp.session_store")


@dataclass(frozen=True)
class StoredSession:
    studio_cookie: str = ""
    gallery_cookie: str = ""
    studio_csrf_token: str = ""
    gallery_csrf_token: str = ""
    updated_at: float = 0.0


class EncryptedSessionStore:
    """Fernet-encrypted JSON file store for Pixieset session cookies."""

    def __init__(self, path: str | None, signing_key: bytes) -> None:
        self._path = Path(path) if path else None
        derived = hmac.new(signing_key, b"pixieset-mcp-session-store-v1", hashlib.sha256).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(derived))

    @property
    def enabled(self) -> bool:
        return self._path is not None

    @property
    def path(self) -> Path | None:
        return self._path

    def load(self) -> StoredSession | None:
        if self._path is None or not self._path.exists():
            return None
        try:
            ciphertext = self._path.read_bytes()
            plaintext = self._fernet.decrypt(ciphertext)
            data = json.loads(plaintext.decode("utf-8"))
        except (OSError, InvalidToken, ValueError):
            LOG.warning("Could not decrypt or parse persisted Pixieset session store; ignoring.")
            return None
        if not isinstance(data, dict):
            return None
        return StoredSession(
            studio_cookie=str(data.get("studio_cookie") or "").strip(),
            gallery_cookie=str(data.get("gallery_cookie") or "").strip(),
            studio_csrf_token=str(data.get("studio_csrf_token") or "").strip(),
            gallery_csrf_token=str(data.get("gallery_csrf_token") or "").strip(),
            updated_at=float(data.get("updated_at") or 0.0),
        )

    def save(
        self,
        *,
        studio_cookie: str,
        gallery_cookie: str,
        studio_csrf_token: str = "",
        gallery_csrf_token: str = "",
    ) -> StoredSession:
        record = StoredSession(
            studio_cookie=studio_cookie.strip(),
            gallery_cookie=gallery_cookie.strip(),
            studio_csrf_token=studio_csrf_token.strip(),
            gallery_csrf_token=gallery_csrf_token.strip(),
            updated_at=time.time(),
        )
        if self._path is None:
            return record
        payload = json.dumps(
            {
                "studio_cookie": record.studio_cookie,
                "gallery_cookie": record.gallery_cookie,
                "studio_csrf_token": record.studio_csrf_token,
                "gallery_csrf_token": record.gallery_csrf_token,
                "updated_at": record.updated_at,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        ciphertext = self._fernet.encrypt(payload)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".session-", dir=str(self._path.parent))
        try:
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "wb") as fh:
                fh.write(ciphertext)
            os.replace(tmp_name, self._path)
            try:
                os.chmod(self._path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return record

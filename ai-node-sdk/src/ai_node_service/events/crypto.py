# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Optional at-rest payload encryption for the durable event inbox."""

from __future__ import annotations

import json

from cryptography.fernet import Fernet, InvalidToken


class PayloadCipher:
    def __init__(self, key: str | None = None) -> None:
        self._fernet = Fernet(key.encode("utf-8")) if key else None

    @property
    def enabled(self) -> bool:
        return self._fernet is not None

    def encrypt(self, payload: dict) -> dict:
        if self._fernet is None:
            return payload
        token = self._fernet.encrypt(json.dumps(payload, separators=(",", ":")).encode())
        return {"__dw_encrypted__": token.decode("ascii")}

    def decrypt(self, payload: dict) -> dict:
        if self._fernet is None:
            return payload
        token = payload.get("__dw_encrypted__")
        if not isinstance(token, str):
            # Backward-compatible plaintext rows remain readable.
            return payload
        try:
            return json.loads(self._fernet.decrypt(token.encode("ascii")))
        except InvalidToken as exc:
            raise ValueError("encrypted event payload cannot be decrypted") from exc

"""Per-person Fernet keys that seal private fields before they reach a store."""

import os
import re
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

PREFIX = "wgs1:"
_PERSON_ID = re.compile(r"^[a-z0-9_-]{1,64}$")


class MissingKeyError(RuntimeError):
    def __init__(self, person_id: str) -> None:
        super().__init__(f"no key for {person_id}")
        self.person_id = person_id


class SealError(ValueError):
    """The value is not a token made with this person's key."""


class KeyRing:
    def __init__(self, key_dir: Path) -> None:
        self.key_dir = Path(key_dir)

    def _path(self, person_id: str) -> Path:
        if not isinstance(person_id, str) or not _PERSON_ID.fullmatch(person_id):
            raise ValueError("person_id must match ^[a-z0-9_-]{1,64}$")
        return self.key_dir / f"{person_id}.key"

    def has_key(self, person_id: str) -> bool:
        return self._path(person_id).is_file()

    def _fernet(self, person_id: str, *, create: bool) -> Fernet:
        path = self._path(person_id)
        if not path.is_file():
            if not create:
                raise MissingKeyError(person_id)
            self.key_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(Fernet.generate_key())
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        return Fernet(path.read_bytes().strip())

    def seal(self, person_id: str, text: str) -> str:
        token = self._fernet(person_id, create=True).encrypt(text.encode("utf-8"))
        return PREFIX + token.decode("ascii")

    def unseal(self, person_id: str, value: str) -> str:
        fernet = self._fernet(person_id, create=False)
        if not isinstance(value, str) or not value.startswith(PREFIX):
            raise SealError("value is not sealed")
        try:
            return fernet.decrypt(value[len(PREFIX) :].encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeError):
            raise SealError("value cannot be unsealed with this key") from None


__all__ = ["PREFIX", "KeyRing", "MissingKeyError", "SealError"]

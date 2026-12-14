"""The person's OpenRouter key: kept in one file of the data folder that only they can read (mode 0600), given to a
run through its environment, and never shown, logged or written into a config."""
from __future__ import annotations

import os
import re
from pathlib import Path

from harness.web.models import KEY_ENV

FILE = "openrouter.key"
_SHAPE = re.compile(r"[\x21-\x7e]{16,300}\Z")


class KeyStore:
    def __init__(self, data: Path):
        self.path = Path(data) / FILE

    def save(self, text: str) -> None:
        """``ValueError`` (which never holds the text) when it cannot be a key."""
        key = str(text).strip()
        if not _SHAPE.match(key):
            raise ValueError("That does not look like a key. It is one long word that usually starts with sk-or-.")
        tmp = self.path.with_name(FILE + ".writing")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(key + "\n")
        os.replace(tmp, self.path)

    def read(self) -> str | None:
        try:
            return self.path.read_text(encoding="ascii").strip() or None
        except (OSError, UnicodeDecodeError):
            return None

    def forget(self) -> None:
        self.path.unlink(missing_ok=True)

    def environ(self, base: dict[str, str] | None = None) -> dict[str, str]:
        """The environment a run gets: this process's, with the key under its usual name when there is one."""
        env = dict(os.environ if base is None else base)
        key = self.read()
        if key:
            env[KEY_ENV] = key
        return env

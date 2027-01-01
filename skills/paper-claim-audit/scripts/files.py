"""Local-only input handling. Never run a referenced script or follow a link."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

RANK = {"PASS": 0, "REVIEW": 1, "UNKNOWN": 2, "BLOCKED": 3}
EXIT = {"PASS": 0, "REVIEW": 1, "BLOCKED": 2, "UNKNOWN": 3}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_BYTES = 16 * 1024 * 1024


class Issue(ValueError):
    def __init__(self, code: str, status: str = "BLOCKED"):
        super().__init__(code)
        self.code, self.status = code, status


def require(condition, code):
    if not condition:
        raise Issue(code)


def identifier(value):
    require(isinstance(value, str) and IDENTIFIER.fullmatch(value), "invalid_id")
    return value


def text(value):
    return isinstance(value, str) and bool(value.strip())


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate_key")
        result[key] = value
    return result


def invalid_number(_):
    raise Issue("invalid_number")


def parse_json(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_float=str, parse_constant=invalid_number)


def relative(name):
    require(text(name), "invalid_path")
    for part in name.split("/"):
        require(part not in ("", ".", "..") and not part.endswith((" ", "."))
                and not re.search(r'[\\:*?"<>|\x00-\x1f]', part)
                and not re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\..*)?", part, re.I),
                "invalid_path")
    return name


def read(root: Path | None, name: str, external=False):
    relative(name)
    if root is None:
        raise Issue("external_unavailable", "UNKNOWN")
    try:
        path = root
        for part in name.split("/"):
            path = path / part
            require(not path.is_symlink() and not path.is_junction(), "invalid_path")
        if not path.exists() and external:
            raise Issue("external_unavailable", "UNKNOWN")
        require(path.is_file(), "file_missing")
        require(path.resolve().is_relative_to(root), "invalid_path")
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        require(len(raw) <= MAX_BYTES, "file_too_large")
        return raw
    except OSError:
        raise Issue("file_unreadable", "UNKNOWN") from None


def sha(data):
    return hashlib.sha256(data).hexdigest()

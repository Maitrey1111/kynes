"""Deterministic hashing, timestamp, and portable relative-path helpers."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from kynes.errors import ValidationError

SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


# INFO: Return current UTC timestamp in ISO-8601 format with Z suffix.
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


# INFO: Serialize a JSON-compatible object deterministically to UTF-8 bytes.
def canonical_json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


# INFO: Compute SHA-256 hex digest for raw bytes.
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# INFO: Compute SHA-256 hex digest for a file in streaming chunks.
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


# INFO: Return shortened prefix of a SHA-256 hex digest.
def short_hash(digest: str, length: int = 8) -> str:
    return digest[:length]


# INFO: Validate that a workflow or identifier slug is safe and portable.
def validate_slug(name: str, *, label: str = "name") -> str:
    cleaned = name.strip()
    if not SLUG_RE.match(cleaned) or ".." in cleaned:
        raise ValidationError(
            f"Invalid {label} '{name}'. Use letters, digits, '.', '-', or '_'."
        )
    return cleaned


# INFO: Normalize and enforce a safe relative POSIX path with no traversal or absolute roots.
def safe_rel_path(raw_path: str | Path) -> str:
    text = str(raw_path).strip().replace("\\", "/")
    if not text:
        raise ValidationError("Path cannot be empty.")
    if text.startswith("/") or (len(text) >= 2 and text[1] == ":"):
        raise ValidationError(f"Absolute paths are not portable across PCs: '{raw_path}'.")
    parts = [p for p in PurePosixPath(text).parts if p not in ("", ".")]
    if not parts:
        return "."
    if any(part == ".." for part in parts):
        raise ValidationError(f"Parent traversal ('..') is not allowed: '{raw_path}'.")
    return "/".join(parts)


# INFO: Compute relative POSIX path of a target path under a base directory.
def rel_posix(target: Path, base: Path) -> str:
    return target.resolve().relative_to(base.resolve()).as_posix()

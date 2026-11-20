# -*- coding: utf-8 -*-
"""ASCII-only filename helpers for build, review, and project archives."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path

_ALLOWED = re.compile(r"[^A-Za-z0-9._-]+")


def ascii_slug(value: str, fallback: str = "Project", max_length: int = 80) -> str:
    """Return a stable ASCII slug while keeping the original text in metadata."""
    raw = str(value or "").strip()
    normalized = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    slug = _ALLOWED.sub("_", normalized).strip(" ._-")
    slug = re.sub(r"_+", "_", slug)
    if not slug:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10] if raw else "default"
        slug = f"{fallback}_{digest}"
    return slug[:max_length].rstrip(" ._-") or fallback


def ascii_copy_name(path: Path, prefix: str = "File") -> str:
    """Create an ASCII filename that remains unique for non-ASCII originals."""
    source = Path(path)
    stem = ascii_slug(source.stem, prefix, 64)
    suffix = source.suffix.lower()
    if not suffix or any(ord(ch) > 127 for ch in suffix):
        suffix = ""
    digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:8]
    return f"{stem}_{digest}{suffix}"


def is_ascii_path(path: str | Path) -> bool:
    try:
        str(path).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False

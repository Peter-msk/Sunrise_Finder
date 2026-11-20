# -*- coding: utf-8 -*-
"""SHA256 무결성 검증."""
from __future__ import annotations

import hashlib
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256(path: Path, expected: str) -> bool:
    expected = str(expected or "").strip().lower()
    if not expected:
        return False
    return sha256_file(Path(path)).lower() == expected

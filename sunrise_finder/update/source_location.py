# -*- coding: utf-8 -*-
"""Canonical local-path and URL classification for update resources.

Windows drive paths are detected before ``urlparse`` because values such as
``F:\\release\\latest.json`` are otherwise misclassified as the URL scheme
``f:``.  All update metadata, notice and artifact readers must use this module
so the same source value cannot be classified differently between stages.
"""
from __future__ import annotations

import ntpath
from pathlib import Path
from urllib.parse import unquote, urlparse


def is_windows_absolute_path(value: str) -> bool:
    """Return ``True`` for drive-letter and UNC absolute paths on any OS."""
    text = str(value or "").strip()
    if not text:
        return False
    drive, tail = ntpath.splitdrive(text)
    return bool(drive and tail.startswith(("\\", "/"))) or text.startswith(("\\\\", "//"))


def local_path_from_source(value: str) -> Path | None:
    """Convert a plain path or ``file:`` URL to :class:`Path`.

    Network URLs and unsupported schemes return ``None``.  UNC authorities in
    ``file://server/share/...`` are preserved instead of being discarded.
    """
    text = str(value or "").strip()
    if not text:
        return None
    if is_windows_absolute_path(text):
        return Path(text).expanduser()

    parsed = urlparse(text)
    scheme = parsed.scheme.lower()
    if scheme == "file":
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            return None
        path_text = unquote(parsed.path)
        host = parsed.netloc.strip()
        if host and host.lower() != "localhost":
            path_text = f"//{host}{path_text}"
        elif path_text.startswith("/") and len(path_text) > 2 and path_text[2] == ":":
            path_text = path_text[1:]
        return Path(path_text).expanduser()
    if scheme:
        return None
    return Path(text).expanduser()


def source_file_name(value: str) -> str:
    """Return a separator-safe basename from a path or URL on any OS."""
    text = str(value or "").strip()
    if not text:
        return ""
    local = local_path_from_source(text)
    candidate = str(local) if local is not None else unquote(urlparse(text).path)
    name = ntpath.basename(candidate.rstrip("/\\"))
    return "" if name in {"", ".", ".."} else name

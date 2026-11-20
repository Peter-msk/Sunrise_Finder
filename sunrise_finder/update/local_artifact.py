# -*- coding: utf-8 -*-
"""Resolve a locally staged update artifact beside latest.json or the app."""
from __future__ import annotations

import os
from pathlib import Path

from ..utils.paths import candidate_dirs
from .schema import LatestRelease
from .source_location import local_path_from_source, source_file_name


def source_path(value: str) -> Path | None:
    """Backward-compatible alias for the canonical local source parser."""
    return local_path_from_source(value)


def resolve_local_artifact(latest: LatestRelease, metadata_source: str = "") -> Path | None:
    """Find the declared package without accepting arbitrary or mismatched names."""
    file_name = source_file_name(latest.download_file_name)
    if not file_name or not latest.sha256:
        return None
    if latest.is_onefile and not file_name.lower().endswith(".exe"):
        return None
    if latest.is_zip_package and not file_name.lower().endswith(".zip"):
        return None

    folders: list[Path] = []
    metadata_path = local_path_from_source(metadata_source)
    if metadata_path is not None:
        try:
            folders.append(metadata_path.resolve().parent)
        except (OSError, RuntimeError):
            folders.append(metadata_path.parent)
    folders.extend(Path(folder) for folder in candidate_dirs())

    seen: set[str] = set()
    for folder in folders:
        try:
            candidate = (folder / file_name).resolve()
        except (OSError, RuntimeError):
            continue
        key = os.path.normcase(str(candidate))
        if key in seen:
            continue
        seen.add(key)
        try:
            if not candidate.is_file():
                continue
            if latest.file_size_bytes and candidate.stat().st_size != latest.file_size_bytes:
                continue
        except OSError:
            continue
        return candidate
    return None

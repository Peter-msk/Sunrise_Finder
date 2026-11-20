# -*- coding: utf-8 -*-
"""Relink project assets after moving a project between PCs.

Path matching is intentionally independent of the host OS. A project created on a
Windows PC can therefore be inspected/relinked on another machine without relying on
``pathlib.Path`` to interpret the old drive/UNC syntax.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..models import FieldSurveyState
from .photo_workflow_service import PhotoWorkflowService


@dataclass(frozen=True)
class AssetRelinkResult:
    photos_relinked: int = 0
    overlays_relinked: int = 0
    unresolved: int = 0
    scanned_files: int = 0


def _portable_parts(value: str) -> tuple[str, ...]:
    """Return case-folded path components for Windows/UNC/POSIX text on any OS."""
    text = str(value or "").strip().replace("\\", "/")
    # Strip a Windows drive prefix only for comparison; the actual source is retained.
    if len(text) >= 2 and text[1] == ":":
        text = text[2:]
    return tuple(part.casefold() for part in text.split("/") if part not in {"", "."})


def _portable_basename(value: str) -> str:
    parts = _portable_parts(value)
    return parts[-1] if parts else ""


def _best_relative_match(old_path: str, root: Path, matches: list[Path]) -> Path | None:
    """Resolve duplicate basenames by the longest matching relative path suffix.

    A unique suffix of at least two components (parent/file) is required. This avoids
    silently choosing an arbitrary duplicate when only the filename matches.
    """
    old_parts = _portable_parts(old_path)
    if len(old_parts) < 2 or len(matches) < 2:
        return None
    scored: list[tuple[int, Path]] = []
    for candidate in matches:
        try:
            rel_parts = tuple(part.casefold() for part in candidate.relative_to(root).parts)
        except ValueError:
            rel_parts = tuple(part.casefold() for part in candidate.parts)
        score = 0
        for old_part, new_part in zip(reversed(old_parts), reversed(rel_parts)):
            if old_part != new_part:
                break
            score += 1
        scored.append((score, candidate))
    scored.sort(key=lambda item: item[0], reverse=True)
    if not scored or scored[0][0] < 2:
        return None
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


class ProjectAssetService:
    @staticmethod
    def relink_missing(state: FieldSurveyState, root: Path) -> AssetRelinkResult:
        root = Path(root)
        files = [p for p in root.rglob("*") if p.is_file()]
        photo_candidates = [p for p in files if p.suffix.lower() in {".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".png", ".bmp"}]
        photo_result = PhotoWorkflowService.relink_missing(state.photos, root, candidates=photo_candidates)
        by_name: dict[str, list[Path]] = {}
        for path in files:
            by_name.setdefault(path.name.casefold(), []).append(path)
        overlay_count = 0
        unresolved = int(photo_result.unresolved)
        for layer in state.overlays:
            source_text = str(layer.source_path or "").strip()
            source = Path(source_text) if source_text else None
            if source and source.is_file():
                continue
            name = _portable_basename(source_text)
            matches = by_name.get(name, []) if name else []
            match: Path | None = None
            if len(matches) == 1:
                match = matches[0]
            elif len(matches) > 1:
                match = _best_relative_match(source_text, root, matches)
            if match is not None:
                layer.source_path = str(match.resolve())
                overlay_count += 1
            elif name:
                unresolved += 1
        return AssetRelinkResult(
            photos_relinked=int(photo_result.relinked),
            overlays_relinked=overlay_count,
            unresolved=unresolved,
            scanned_files=len(files),
        )

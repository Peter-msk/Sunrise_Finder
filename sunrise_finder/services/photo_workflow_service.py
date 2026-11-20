# -*- coding: utf-8 -*-
"""Photo relinking and photo-to-survey-point association workflows."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from ..models import PhotoRecord, SurveyPoint
from .native_accel import batch_nearest_points, fast_file_fingerprint, native_available
from .photo_metadata_service import PhotoMetadataService


@dataclass(frozen=True)
class RelinkResult:
    relinked: int = 0
    unresolved: int = 0
    scanned_files: int = 0
    native_acceleration: bool = False


class PhotoWorkflowService:
    @staticmethod
    def enrich_file_identity(photo: PhotoRecord) -> None:
        path = Path(photo.file_path)
        if not path.is_file():
            return
        stat = path.stat()
        photo.file_size_bytes = int(stat.st_size)
        photo.modified_ns = int(stat.st_mtime_ns)
        if not photo.fingerprint:
            fingerprint, engine = fast_file_fingerprint(path)
            photo.fingerprint = fingerprint
            photo.fingerprint_engine = engine

    @classmethod
    def relink_missing(cls, photos: Sequence[PhotoRecord], root: str | Path, candidates: Sequence[Path] | None = None) -> RelinkResult:
        """Relink missing originals using fingerprint first and filename/size second.

        A caller that already scanned the root may supply ``candidates`` to avoid
        a second recursive filesystem walk.
        """
        candidates = list(candidates) if candidates is not None else PhotoMetadataService.files_in_folder(root)
        by_name: dict[str, list[Path]] = defaultdict(list)
        by_name_size: dict[tuple[str, int], list[Path]] = defaultdict(list)
        for path in candidates:
            try:
                size = int(path.stat().st_size)
            except OSError:
                continue
            by_name[path.name.lower()].append(path)
            by_name_size[(path.name.lower(), size)].append(path)

        fingerprint_cache: dict[Path, tuple[str, str]] = {}

        def fingerprint(path: Path) -> tuple[str, str]:
            if path not in fingerprint_cache:
                fingerprint_cache[path] = fast_file_fingerprint(path)
            return fingerprint_cache[path]

        relinked = 0
        unresolved = 0
        for photo in photos:
            current = Path(photo.file_path) if photo.file_path else Path()
            if current.is_file():
                cls.enrich_file_identity(photo)
                continue
            possible = by_name_size.get((photo.file_name.lower(), int(photo.file_size_bytes or 0)), [])
            if not possible:
                possible = by_name.get(photo.file_name.lower(), [])
            match: Path | None = None
            if photo.fingerprint:
                for candidate in possible:
                    try:
                        value, _engine = fingerprint(candidate)
                    except Exception:
                        continue
                    if value == photo.fingerprint:
                        match = candidate
                        break
            if match is None and len(possible) == 1:
                match = possible[0]
            if match is None:
                unresolved += 1
                continue
            photo.file_path = str(match.resolve())
            cls.enrich_file_identity(photo)
            photo.status = "원본 재연결" if photo.has_gps() else "원본 재연결·위치정보 없음"
            relinked += 1
        return RelinkResult(relinked, unresolved, len(candidates), native_available())

    @staticmethod
    def _point_coords(points: Sequence[SurveyPoint]) -> tuple[list[SurveyPoint], list[tuple[float, float]]]:
        valid_points: list[SurveyPoint] = []
        coords: list[tuple[float, float]] = []
        for point in points:
            try:
                lon = float(point.x)
                lat = float(point.y)
            except Exception:
                continue
            valid_points.append(point)
            coords.append((lat, lon))
        return valid_points, coords

    @classmethod
    def auto_link_nearest(
        cls,
        photos: Sequence[PhotoRecord],
        points: Sequence[SurveyPoint],
        max_distance_m: float = 500.0,
    ) -> tuple[int, list[tuple[str, str, float]]]:
        """Associate GPS photos with the nearest survey point without moving them."""
        valid_points, point_coords = cls._point_coords(points)
        photo_rows: list[PhotoRecord] = []
        photo_coords: list[tuple[float, float]] = []
        for photo in photos:
            try:
                lon = float(photo.longitude)
                lat = float(photo.latitude)
            except Exception:
                continue
            photo_rows.append(photo)
            photo_coords.append((lat, lon))
        if not photo_rows or not point_coords:
            return 0, []
        nearest = batch_nearest_points(photo_coords, point_coords, max_distance_m)
        linked = 0
        details: list[tuple[str, str, float]] = []
        for photo, (point_index, distance) in zip(photo_rows, nearest):
            if point_index < 0:
                continue
            point = valid_points[point_index]
            photo.linked_point_id = int(point.point_id)
            if not photo.location_source:
                photo.location_source = "EXIF"
            linked += 1
            details.append((photo.file_name, point.name or f"지점 {point.point_id}", float(distance)))
        return linked, details

    @staticmethod
    def link_to_point(photo: PhotoRecord, point: SurveyPoint, use_point_location: bool) -> None:
        photo.linked_point_id = int(point.point_id)
        if use_point_location or not photo.has_gps():
            photo.longitude = str(point.x or "")
            photo.latitude = str(point.y or "")
            photo.gps_status = "지점 연결"
            photo.location_source = "SURVEY_POINT"
            photo.status = "지도표시 가능·지점 연결" if photo.has_gps() else "지점 좌표 없음"
        elif not photo.location_source:
            photo.location_source = "EXIF"

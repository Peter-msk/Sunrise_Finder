# -*- coding: utf-8 -*-
"""현장사진 EXIF/GPS 메타데이터 판독 및 지도용 썸네일 생성."""
from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Iterable

from PIL import ExifTags, Image

from ..models import PhotoRecord
from ..constants import LOCAL_MAP_PUBLIC_ORIGIN
from .native_accel import fast_file_fingerprint


class PhotoMetadataError(RuntimeError):
    pass


class PhotoMetadataService:
    SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".png", ".bmp"}

    @staticmethod
    def _ratio(value) -> float:
        try:
            return float(value)
        except Exception:
            try:
                return float(value.numerator) / float(value.denominator)
            except Exception:
                return 0.0

    @classmethod
    def _dms_to_decimal(cls, values, ref: str) -> float | None:
        try:
            d, m, s = values
            result = cls._ratio(d) + cls._ratio(m) / 60.0 + cls._ratio(s) / 3600.0
            if str(ref or "").upper() in {"S", "W"}:
                result *= -1.0
            return result
        except Exception:
            return None

    @staticmethod
    def normalize_direction(value) -> float | None:
        """EXIF/수동 입력 촬영방향을 0≤값<360 범위로 정규화한다."""
        try:
            n = float(value)
        except Exception:
            return None
        if not (n == n) or n in (float("inf"), float("-inf")):
            return None
        return n % 360.0

    @staticmethod
    def _exif_dict(image: Image.Image) -> dict:
        try:
            raw = image.getexif()
        except Exception:
            return {}
        result = {}
        for tag_id, value in raw.items():
            name = ExifTags.TAGS.get(tag_id, str(tag_id))
            result[name] = value
        # Pillow에서는 GPSInfo 값이 IFD offset 정수로 노출될 수 있으므로
        # 반드시 get_ifd()를 우선 사용한다. 일부 구형 파일은 dict를 직접 반환한다.
        gps_raw = None
        try:
            gps_raw = raw.get_ifd(34853)  # ExifTags.Base.GPSInfo
        except Exception:
            gps_raw = result.get("GPSInfo")
        if isinstance(gps_raw, dict):
            result["GPSInfo"] = {ExifTags.GPSTAGS.get(k, str(k)): v for k, v in gps_raw.items()}
        else:
            result.pop("GPSInfo", None)
        return result

    @staticmethod
    def _display_value(value) -> str:
        if value in (None, ""):
            return ""
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace").strip("\x00")
        return str(value).strip()

    @classmethod
    def read_photo(cls, path: str | Path) -> PhotoRecord:
        source = Path(path).expanduser().resolve()
        if not source.is_file():
            raise PhotoMetadataError(f"사진 파일을 찾을 수 없습니다: {source}")
        if source.suffix.lower() not in cls.SUPPORTED_EXTENSIONS:
            raise PhotoMetadataError(f"지원하지 않는 사진 형식입니다: {source.suffix}")

        stat = source.stat()
        photo_id = hashlib.sha256(f"{source}|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8", errors="ignore")).hexdigest()[:20]
        fingerprint, fingerprint_engine = fast_file_fingerprint(source)
        try:
            with Image.open(source) as image:
                exif = cls._exif_dict(image)
                width, height = image.size
                gps = exif.get("GPSInfo") if isinstance(exif.get("GPSInfo"), dict) else {}
                lat = cls._dms_to_decimal(gps.get("GPSLatitude"), gps.get("GPSLatitudeRef", "")) if gps else None
                lon = cls._dms_to_decimal(gps.get("GPSLongitude"), gps.get("GPSLongitudeRef", "")) if gps else None
                altitude = cls._ratio(gps.get("GPSAltitude")) if gps and gps.get("GPSAltitude") not in (None, "") else None
                altitude_ref = gps.get("GPSAltitudeRef", 0) if gps else 0
                if isinstance(altitude_ref, (bytes, bytearray)):
                    altitude_ref = altitude_ref[0] if altitude_ref else 0
                if gps and int(cls._ratio(altitude_ref)) == 1 and altitude is not None:
                    altitude *= -1.0
                direction_raw = None
                if gps:
                    direction_raw = gps.get("GPSImgDirection")
                    if direction_raw in (None, ""):
                        # 일부 카메라/드론은 촬영방향 대신 목적방위 태그만 기록한다.
                        direction_raw = gps.get("GPSDestBearing")
                direction = cls.normalize_direction(cls._ratio(direction_raw)) if direction_raw not in (None, "") else None
                captured_at = cls._display_value(exif.get("DateTimeOriginal") or exif.get("DateTimeDigitized") or exif.get("DateTime"))
                make = cls._display_value(exif.get("Make"))
                model = cls._display_value(exif.get("Model"))
                orientation = int(cls._ratio(exif.get("Orientation", 1)) or 1)
                gps_status = "GPS 확인" if lat is not None and lon is not None else "GPS 없음"
                return PhotoRecord(
                    photo_id=photo_id,
                    file_path=str(source),
                    file_name=source.name,
                    captured_at=captured_at,
                    longitude="" if lon is None else f"{lon:.8f}",
                    latitude="" if lat is None else f"{lat:.8f}",
                    altitude_m="" if altitude is None else f"{altitude:.1f}",
                    direction_deg="" if direction is None else f"{direction:.1f}",
                    camera_make=make,
                    camera_model=model,
                    width_px=int(width),
                    height_px=int(height),
                    orientation=orientation,
                    gps_status=gps_status,
                    status="지도표시 가능" if gps_status == "GPS 확인" else "위치정보 없음",
                    file_size_bytes=int(stat.st_size),
                    modified_ns=int(stat.st_mtime_ns),
                    fingerprint=fingerprint,
                    fingerprint_engine=fingerprint_engine,
                    location_source="EXIF" if gps_status == "GPS 확인" else "",
                )
        except PhotoMetadataError:
            raise
        except Exception as exc:
            raise PhotoMetadataError(f"사진 메타데이터 판독 실패: {source.name}: {exc}") from exc

    @classmethod
    def read_many(
        cls,
        paths: Iterable[str | Path],
        *,
        max_workers: int = 4,
        progress_callback=None,
        cancel_callback=None,
    ) -> tuple[list[PhotoRecord], list[str]]:
        """사진 EXIF를 제한형 병렬 판독하고 입력 순서를 보존한다."""
        items = [Path(p) for p in paths]
        if not items:
            return [], []
        workers = max(1, min(6, int(max_workers or 4), len(items)))
        records_by_index: dict[int, PhotoRecord] = {}
        errors_by_index: dict[int, str] = {}
        completed = 0
        if workers == 1:
            for index, path in enumerate(items):
                if cancel_callback and cancel_callback():
                    break
                try:
                    records_by_index[index] = cls.read_photo(path)
                except Exception as exc:
                    errors_by_index[index] = str(exc)
                completed += 1
                if progress_callback:
                    progress_callback(completed, len(items), path.name)
        else:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sf-photo") as executor:
                future_map = {executor.submit(cls.read_photo, path): (index, path) for index, path in enumerate(items)}
                for future in as_completed(future_map):
                    index, path = future_map[future]
                    if cancel_callback and cancel_callback():
                        for pending in future_map:
                            if not pending.done():
                                pending.cancel()
                    try:
                        records_by_index[index] = future.result()
                    except Exception as exc:
                        errors_by_index[index] = str(exc)
                    completed += 1
                    if progress_callback:
                        progress_callback(completed, len(items), path.name)
        records = [records_by_index[i] for i in sorted(records_by_index)]
        errors = [errors_by_index[i] for i in sorted(errors_by_index)]
        return records, errors

    @classmethod
    def files_in_folder(cls, folder: str | Path) -> list[Path]:
        root = Path(folder)
        if not root.is_dir():
            return []
        return sorted([p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in cls.SUPPORTED_EXTENSIONS])

    @staticmethod
    def thumbnail_data_uri(photo: PhotoRecord, max_size: tuple[int, int] = (420, 300)) -> str:
        from .photo_cache_service import photo_thumbnail_cache

        try:
            return photo_thumbnail_cache().data_uri(photo, max_size)
        except Exception:
            return ""

    @classmethod
    def map_payload(cls, photo: PhotoRecord, *, include_thumbnail: bool = False) -> dict:
        return {
            "photo_id": photo.photo_id,
            "file_name": photo.file_name,
            "captured_at": photo.captured_at,
            "x": photo.longitude,
            "y": photo.latitude,
            "altitude_m": photo.altitude_m,
            "direction_deg": photo.direction_deg,
            "camera": photo.camera_label(),
            "memo": photo.memo,
            "thumbnail": cls.thumbnail_data_uri(photo, (360, 240)) if include_thumbnail else "",
            "thumbnail_url": f"{LOCAL_MAP_PUBLIC_ORIGIN}/api/photo-thumbnail/{photo.photo_id}",
            "gps_status": photo.gps_status,
            "linked_point_id": photo.linked_point_id,
            "location_source": photo.location_source,
        }

    @classmethod
    def map_payloads(cls, photos: Iterable[PhotoRecord], *, include_thumbnails: bool = False) -> list[dict]:
        """지도 마커 payload를 만든다.

        전체 사진 썸네일을 UI 스레드에서 base64로 만들면 시작 지연과 WebEngine 메모리
        급증이 발생하므로 기본은 메타데이터만 전달한다. 팝업을 연 사진만 지연 로드한다.
        """
        return [cls.map_payload(p, include_thumbnail=include_thumbnails) for p in photos if p.has_gps()]

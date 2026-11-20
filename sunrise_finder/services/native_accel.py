# -*- coding: utf-8 -*-
"""Optional C++ acceleration with a behavior-compatible Python fallback."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Sequence

try:  # The extension is optional and collected by PyInstaller when built.
    from sunrise_finder import sunrise_native as _native  # type: ignore
except Exception:
    try:
        import sunrise_native as _native  # type: ignore
    except Exception:
        _native = None

EARTH_RADIUS_M = 6_371_008.8
SAMPLE_BYTES = 64 * 1024


def native_available() -> bool:
    return _native is not None


def _sampled_digest(path: Path) -> str:
    """Return the same sampled FNV-1a fingerprint as the optional C++ module.

    Keeping the native and Python implementations byte-for-byte compatible is
    important: a project created with the C++ extension must still be able to
    relink moved photographs on a PC where only the Python fallback is available.
    """
    size = path.stat().st_size
    hash_value = 14695981039346656037
    fnv_prime = 1099511628211
    mask = 0xFFFFFFFFFFFFFFFF

    def update(data: bytes) -> None:
        nonlocal hash_value
        for value in data:
            hash_value ^= value
            hash_value = (hash_value * fnv_prime) & mask

    update(size.to_bytes(8, "little", signed=False))
    with path.open("rb") as stream:
        offsets = [0]
        if size > SAMPLE_BYTES * 2:
            offsets.append(max(0, size // 2 - SAMPLE_BYTES // 2))
        if size > SAMPLE_BYTES:
            offsets.append(max(0, size - SAMPLE_BYTES))
        for offset in offsets:
            stream.seek(offset)
            update(stream.read(SAMPLE_BYTES))
    return f"{hash_value:016x}"


def fast_file_fingerprint(path: str | Path) -> tuple[str, str]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    if _native is not None:
        try:
            return str(_native.fast_file_fingerprint(str(source))), "cpp-fnv64-sampled-v1"
        except Exception:
            pass
    return _sampled_digest(source), "python-fnv64-sampled-v1"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    if _native is not None:
        try:
            return float(_native.haversine_m(lat1, lon1, lat2, lon2))
        except Exception:
            pass
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, max(0.0, a))))


def batch_nearest_points(
    photo_lat_lon: Sequence[tuple[float, float]],
    point_lat_lon: Sequence[tuple[float, float]],
    max_distance_m: float = -1.0,
) -> list[tuple[int, float]]:
    if _native is not None:
        try:
            values = _native.batch_nearest_points(list(photo_lat_lon), list(point_lat_lon), float(max_distance_m))
            return [(int(idx), float(distance)) for idx, distance in values]
        except Exception:
            pass
    result: list[tuple[int, float]] = []
    for plat, plon in photo_lat_lon:
        best_index = -1
        best_distance = float("inf")
        for idx, (lat, lon) in enumerate(point_lat_lon):
            distance = haversine_m(plat, plon, lat, lon)
            if distance < best_distance:
                best_index, best_distance = idx, distance
        if best_index < 0 or (max_distance_m >= 0 and best_distance > max_distance_m):
            result.append((-1, best_distance))
        else:
            result.append((best_index, best_distance))
    return result

# -*- coding: utf-8 -*-
"""대한민국 주소/경위도 결과의 TM 좌표 자동 보강 서비스.

내부 표준 좌표는 WGS84(EPSG:4326)로 유지하고, 사용자 화면/CSV/프로젝트에는
위치 경도에 따라 Korea 2000 2010 TM 서부·중부·동부·동해 원점 좌표를 함께 제공한다.
원점 선택 경계는 인접 중앙자오선의 중간값(126E/128E/130E)을 사용한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class KoreanTmZone:
    key: str
    name: str
    epsg: str
    central_meridian: float

    @property
    def display_name(self) -> str:
        return f"{self.name} ({self.epsg})"


TM_WEST = KoreanTmZone("west", "서부원점", "EPSG:5185", 125.0)
TM_CENTRAL = KoreanTmZone("central", "중부원점", "EPSG:5186", 127.0)
TM_EAST = KoreanTmZone("east", "동부원점", "EPSG:5187", 129.0)
TM_EAST_SEA = KoreanTmZone("east_sea", "동해원점", "EPSG:5188", 131.0)


@dataclass(frozen=True)
class KoreanTmCoordinate:
    x: float
    y: float
    zone: KoreanTmZone

    def x_text(self, decimals: int = 3) -> str:
        return f"{self.x:.{decimals}f}"

    def y_text(self, decimals: int = 3) -> str:
        return f"{self.y:.{decimals}f}"


class CoordinateTransformError(RuntimeError):
    pass


def _coerce_coordinate(value) -> float:
    """API 공급자 문자열을 안전하게 실수로 변환한다.

    일부 응답은 공백·천단위 쉼표·문자열형 숫자를 반환한다. 대한민국 경위도는
    소수점 표기이므로 쉼표는 제거하고 유한한 값만 허용한다.
    """
    import math
    text = str(value or "").strip().replace(",", "")
    if not text:
        raise CoordinateTransformError("빈 좌표값")
    number = float(text)
    if not math.isfinite(number):
        raise CoordinateTransformError("유한하지 않은 좌표값")
    return number


def normalize_wgs84_pair(x, y) -> tuple[float, float, bool]:
    """공급자별 경도/위도 순서 차이를 정규화한다.

    반환값은 (경도, 위도, 순서교정여부)다. Kakao/TMAP 응답이 정상이라면
    x=경도, y=위도지만, 변형 응답이나 수동 데이터에서 반대로 들어오는 경우를
    대한민국 범위로 판별해 자동 교정한다.
    """
    first = _coerce_coordinate(x)
    second = _coerce_coordinate(y)
    if is_korea_wgs84(first, second):
        return first, second, False
    if is_korea_wgs84(second, first):
        return second, first, True
    raise CoordinateTransformError(
        f"대한민국 WGS84 범위를 벗어난 좌표입니다: x={first}, y={second}"
    )


def is_korea_wgs84(lon: float, lat: float) -> bool:
    return 124.0 <= lon <= 132.5 and 32.5 <= lat <= 39.5


def select_korean_tm_zone(lon: float, lat: float | None = None) -> KoreanTmZone:
    """경도에 따라 가장 가까운 Korea 2000 TM 원점을 선택한다.

    - 124~126E: 서부원점(EPSG:5185)
    - 126~128E: 중부원점(EPSG:5186)
    - 128~130E: 동부원점(EPSG:5187)
    - 130E 이상: 동해원점(EPSG:5188)
    """
    value = float(lon)
    if value < 126.0:
        return TM_WEST
    if value < 128.0:
        return TM_CENTRAL
    if value < 130.0:
        return TM_EAST
    return TM_EAST_SEA


@lru_cache(maxsize=8)
def _transformer_for(target_epsg: str):
    try:
        from pyproj import Transformer  # type: ignore
    except Exception as exc:  # pragma: no cover - requirements에 포함
        raise CoordinateTransformError("pyproj가 없어 TM 좌표를 계산할 수 없습니다.") from exc
    return Transformer.from_crs("EPSG:4326", target_epsg, always_xy=True)


def wgs84_to_auto_tm(lon: float, lat: float) -> KoreanTmCoordinate:
    lon_f = float(lon)
    lat_f = float(lat)
    if not is_korea_wgs84(lon_f, lat_f):
        raise CoordinateTransformError("대한민국 경위도 범위를 벗어나 자동 TM 원점을 선택할 수 없습니다.")
    zone = select_korean_tm_zone(lon_f, lat_f)
    try:
        x, y = _transformer_for(zone.epsg).transform(lon_f, lat_f)
    except Exception as exc:
        raise CoordinateTransformError(f"{zone.display_name} 변환 실패: {exc}") from exc
    return KoreanTmCoordinate(float(x), float(y), zone)


def enrich_search_result_tm(result) -> bool:
    """SearchResult 호환 객체에 TM 보강값을 기록한다.

    성공 여부를 반환하며, 실패 시 기존 WGS84 결과는 그대로 유지한다.
    """
    try:
        if not getattr(result, "x", "") or not getattr(result, "y", ""):
            return False
        lon, lat, swapped = normalize_wgs84_pair(result.x, result.y)
        # 화면과 후속 기능이 동일 좌표 순서를 사용하도록 정규화된 값을 되돌려 쓴다.
        result.x = f"{lon:.7f}".rstrip("0").rstrip(".")
        result.y = f"{lat:.7f}".rstrip("0").rstrip(".")
        tm = wgs84_to_auto_tm(lon, lat)
        result.tm_x = tm.x_text()
        result.tm_y = tm.y_text()
        result.tm_zone = tm.zone.name
        result.tm_crs = tm.zone.epsg
        if swapped:
            memo = str(getattr(result, "memo", "") or "").strip()
            note = "공급자 좌표의 위도/경도 순서를 자동 교정"
            if note not in memo:
                result.memo = f"{memo} | {note}" if memo else note
        return True
    except Exception as exc:
        result.tm_x = ""
        result.tm_y = ""
        result.tm_zone = ""
        result.tm_crs = ""
        # 실패를 조용히 숨기면 POI 결과에서 TM이 비는 원인을 찾기 어렵다. 사용자 비고에는
        # 키나 URL 없이 좌표 변환 사유만 남긴다.
        memo = str(getattr(result, "memo", "") or "").strip()
        note = f"TM 좌표 계산 실패: {exc}"
        if note not in memo:
            result.memo = f"{memo} | {note}" if memo else note
        return False


def tm_display_label(zone: str, crs: str) -> str:
    zone_text = str(zone or "").strip()
    crs_text = str(crs or "").strip()
    if zone_text and crs_text:
        return f"{zone_text} ({crs_text})"
    return zone_text or crs_text

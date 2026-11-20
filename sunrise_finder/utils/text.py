# -*- coding: utf-8 -*-
"""주소 정규화, 좌표 판독, 후보 평가 텍스트 유틸."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ..models import CandidateAddress

def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip())


PROVINCE_ALIASES = {
    "서울": "서울특별시",
    "부산": "부산광역시",
    "대구": "대구광역시",
    "인천": "인천광역시",
    "광주": "광주광역시",
    "대전": "대전광역시",
    "울산": "울산광역시",
    "세종": "세종특별자치시",
    "경기": "경기도",
    "강원": "강원특별자치도",
    "충북": "충청북도",
    "충남": "충청남도",
    "전북": "전북특별자치도",
    "전남": "전라남도",
    "경북": "경상북도",
    "경남": "경상남도",
    "제주": "제주특별자치도",
}


def normalize_road_name_spacing(address: str) -> str:
    """도로명 내부의 비의도적 공백을 JUSO 검색형으로 보정한다.

    예: ``정의로 8길 13`` → ``정의로8길 13``. 건물번호 앞 공백은
    유지하며, ``대로/로/길`` 뒤에 이어지는 숫자형 세부 ``길/번길``만 결합한다.
    """
    text = normalize_space(str(address or "").replace("　", " "))
    patterns = (
        r"([가-힣A-Za-z0-9·-]+(?:대로|로|길))\s+(\d+(?:-\d+)?(?:번길|길))(?=\s|$)",
        r"([가-힣A-Za-z·-]+)\s+(\d+(?:-\d+)?(?:번길|길))(?=\s|$)",
    )
    previous = None
    while text != previous:
        previous = text
        for pattern in patterns:
            text = re.sub(pattern, r"\1\2", text)
    return normalize_space(text)


def normalize_address_text(address: str) -> str:
    """주소 검색 전 정규화. 최종 확정용이 아니라 검색키/후보확장용."""
    text = normalize_road_name_spacing(address)
    parts = text.split(" ")
    if parts:
        first = parts[0]
        if first in PROVINCE_ALIASES:
            parts[0] = PROVINCE_ALIASES[first]
    return normalize_space(" ".join(parts))


def build_search_key(value: str) -> str:
    text = normalize_address_text(value)
    text = re.sub(r"[,.]", " ", text)
    text = normalize_space(text)
    return text.lower()


def looks_like_coordinate(text: str) -> bool:
    nums = re.findall(r"[-+]?\d+(?:\.\d+)?", str(text or ""))
    if len(nums) < 2:
        return False
    try:
        a, b = float(nums[0]), float(nums[1])
    except Exception:
        return False
    # WGS84 또는 국내 TM/UTM-K 범위 가능성
    return (
        (33 <= min(a, b) <= 39 and 124 <= max(a, b) <= 132)
        or (10000 <= abs(a) <= 2000000 and 10000 <= abs(b) <= 3000000)
    )


PROJECTED_CRS_CANDIDATES = [
    # Korea 2000 / UTM-K 계열
    ("UTM-K / Korea 2000 Unified CS (EPSG:5179)", "EPSG:5179"),
    ("Korea 2000 / Central Belt 2010 (EPSG:5186)", "EPSG:5186"),
    ("Korea 2000 / West Belt 2010 (EPSG:5185)", "EPSG:5185"),
    ("Korea 2000 / East Belt 2010 (EPSG:5187)", "EPSG:5187"),
    ("Korea 2000 / East Sea Belt 2010 (EPSG:5188)", "EPSG:5188"),
    ("Korea 2000 / West Belt (EPSG:5180)", "EPSG:5180"),
    ("Korea 2000 / Central Belt (EPSG:5181)", "EPSG:5181"),
    ("Korea 2000 / East Belt (EPSG:5183)", "EPSG:5183"),

    # 사용자가 요청한 Korean 1985 / Bessel TM 계열 전체
    ("Korean 1985 / Central Belt (EPSG:2097)", "EPSG:2097"),
    ("Korean 1985 / Central Belt Jeju (EPSG:5168)", "EPSG:5168"),
    ("Korean 1985 / East Belt (EPSG:2096)", "EPSG:2096"),
    ("Korean 1985 / East Sea Belt (EPSG:5167)", "EPSG:5167"),
    ("Korean 1985 / Modified Central Belt (EPSG:5174)", "EPSG:5174"),
    ("Korean 1985 / Modified Central Belt Jeju (EPSG:5175)", "EPSG:5175"),
    ("Korean 1985 / Modified East Belt (EPSG:5176)", "EPSG:5176"),
    ("Korean 1985 / Modified East Sea Belt (EPSG:5177)", "EPSG:5177"),
    ("Korean 1985 / Modified West Belt (EPSG:5173)", "EPSG:5173"),
    ("Korean 1985 / Unified CS (EPSG:5178)", "EPSG:5178"),
    ("Korean 1985 / West Belt (EPSG:2098)", "EPSG:2098"),

    # ArcGIS ESRI 코드 계열(현장 CAD/GIS에서 자주 노출됨)
    ("Korean_1985_Korea_Unified_Coordinate_System (ESRI:102040)", "ESRI:102040"),
    ("Korean_1985_Modified_Korea_West_Belt (ESRI:102085)", "ESRI:102085"),
    ("Korean_1985_Modified_Korea_Central_Belt (ESRI:102086)", "ESRI:102086"),
    ("Korean_1985_Modified_Korea_Central_Belt_Jeju (ESRI:102087)", "ESRI:102087"),
    ("Korean_1985_Modified_Korea_East_Belt (ESRI:102088)", "ESRI:102088"),
    ("Korean_1985_Modified_Korea_East_Sea_Belt (ESRI:102089)", "ESRI:102089"),

    # Tokyo 1892 / Korea Belt 계열
    ("Tokyo 1892 / Korea West Belt (EPSG:5169)", "EPSG:5169"),
    ("Tokyo 1892 / Korea Central Belt (EPSG:5170)", "EPSG:5170"),
    ("Tokyo 1892 / Korea East Belt (EPSG:5172)", "EPSG:5172"),
]


def _korea_wgs84_bounds(lon: float, lat: float) -> bool:
    return 124 <= lon <= 132 and 33 <= lat <= 39


def _rank_projected_crs(label: str, source_text: str) -> int:
    text = str(source_text or "").lower()
    label_l = label.lower()
    rank = 100
    if "utm" in text and "5179" in label_l:
        rank -= 60
    if "utm-k" in text and "5179" in label_l:
        rank -= 70
    if "bessel" in text and ("bessel" in label_l or "517" in label_l):
        rank -= 55
    if "katec" in text and "5178" in label_l:
        rank -= 65
    if "central" in text or "중부" in text:
        if "central" in label_l or "modifiedcentral" in label_l:
            rank -= 30
    if "west" in text or "서부" in text:
        if "west" in label_l:
            rank -= 30
    if "eastsea" in text or "동해" in text:
        if "eastsea" in label_l:
            rank -= 30
    elif "east" in text or "동부" in text:
        if "east" in label_l and "eastsea" not in label_l:
            rank -= 30
    return rank


def _transform_projected_to_wgs84(a: float, b: float, source_text: str) -> Optional[Tuple[float, float, str, str]]:
    """pyproj가 있는 경우 국내 TM/UTM-K/Bessel 후보 CRS를 WGS84로 변환한다.

    명시 EPSG가 없으면 여러 국내 투영좌표계를 시험하고 대한민국 경위도 범위에 들어오는
    첫 번째 후보를 선택한다. 여러 후보가 가능한 경우 사용자가 입력한 UTM-K/Bessel/권역
    힌트를 우선한다.
    """
    try:
        from pyproj import Transformer  # type: ignore
    except Exception:
        return None

    text = str(source_text or "")
    explicit = re.search(r"epsg\s*[:=]?\s*(\d{4,5})", text, flags=re.IGNORECASE)
    candidates = PROJECTED_CRS_CANDIDATES
    if explicit:
        epsg = explicit.group(1)
        candidates = [(f"EPSG:{epsg}", f"EPSG:{epsg}")]

    valid: List[Tuple[int, float, float, str, str]] = []
    for label, epsg in candidates:
        try:
            transformer = Transformer.from_crs(epsg, "EPSG:4326", always_xy=True)
        except Exception:
            continue
        for x_in, y_in, flip_note in ((a, b, ""), (b, a, "X/Y자동반전")):
            try:
                lon, lat = transformer.transform(x_in, y_in)
            except Exception:
                continue
            if _korea_wgs84_bounds(lon, lat):
                rank = _rank_projected_crs(label, text) + (5 if flip_note else 0)
                valid.append((rank, lon, lat, label, flip_note))

    if not valid:
        return None
    valid.sort(key=lambda item: item[0])
    _, lon, lat, label, flip_note = valid[0]
    memo = f"{label} → WGS84 변환" + (f"; {flip_note}" if flip_note else "")
    return lon, lat, label, memo


def parse_coordinate_pair(text: str) -> Optional[Tuple[float, float, str, str]]:
    """좌표 문자열을 WGS84 x/y로 해석한다.

    WGS84 경위도는 즉시 판독하고, 국내 TM/UTM-K/Bessel 계열로 보이는 좌표는
    pyproj가 설치된 경우 WGS84로 변환한다. pyproj가 없거나 후보 CRS가 불명확하면
    변환 필요 상태를 반환하여 결과표에서 수동검토할 수 있게 한다.
    """
    raw_text = str(text or "")
    # EPSG:5179 같은 좌표계 선언 숫자는 좌표값으로 오인하지 않도록 제거한 뒤 좌표 숫자를 추출한다.
    coord_text = re.sub(r"epsg\s*[:=]?\s*\d{4,5}", " ", raw_text, flags=re.IGNORECASE)
    nums = re.findall(r"[-+]?\d+(?:\.\d+)?", coord_text)
    if len(nums) < 2:
        return None
    a, b = float(nums[0]), float(nums[1])

    # WGS84: lon, lat 또는 lat, lon 자동 반전
    if 124 <= a <= 132 and 33 <= b <= 39:
        return a, b, "WGS84", "정상"
    if 33 <= a <= 39 and 124 <= b <= 132:
        return b, a, "WGS84", "X/Y자동반전"

    converted = _transform_projected_to_wgs84(a, b, str(text or ""))
    if converted:
        lon, lat, crs_label, memo = converted
        return lon, lat, crs_label, memo

    return a, b, "추정_TM/UTM-K/Bessel", "좌표계 변환 필요: pyproj 미설치 또는 후보 CRS 불명확"


def extract_lot_number(text: str) -> Tuple[str, str]:
    """주소에서 본번/부번 추출."""
    m = re.search(r"(\d+)(?:\s*-\s*(\d+))?", text)
    if not m:
        return "", ""
    return m.group(1), m.group(2) or "0"


def extract_structural_tokens(address: str) -> Dict[str, str]:
    """주소 구조 기반 후보 선택용 간단 토큰 추출."""
    text = normalize_address_text(address)
    tokens = text.split()
    data = {
        "sido": "",
        "sigungu": "",
        "emd": "",
        "li": "",
        "bun": "",
        "ji": "",
    }
    for t in tokens:
        if t.endswith(("특별시", "광역시", "특별자치시", "특별자치도", "도")):
            data["sido"] = t
        elif t.endswith(("시", "군", "구")) and not data["sigungu"]:
            data["sigungu"] = t
        elif t.endswith(("읍", "면", "동")):
            data["emd"] = t
        elif t.endswith("리"):
            data["li"] = t
    bun, ji = extract_lot_number(text)
    data["bun"] = bun
    data["ji"] = ji
    return data


def candidate_score_and_reason(input_address: str, cand: CandidateAddress) -> Tuple[int, str, bool]:
    """하드코딩/유사도 없이 구조 일치 기반으로 후보 평가."""
    input_tokens = extract_structural_tokens(input_address)
    cand_addr = cand.jibun_addr or cand.road_addr
    cand_tokens = extract_structural_tokens(cand_addr)

    score = 0
    reasons: List[str] = []

    for key, weight, label in [
        ("sido", 2, "시도"),
        ("sigungu", 3, "시군구"),
        ("emd", 3, "읍면동"),
        ("li", 4, "리"),
        ("bun", 4, "본번"),
        ("ji", 2, "부번"),
    ]:
        inp = input_tokens.get(key, "")
        cv = cand_tokens.get(key, "")
        if inp and cv and inp == cv:
            score += weight
            reasons.append(f"{label}일치")
        elif inp and key in {"li", "bun"} and not cv:
            reasons.append(f"후보{label}불명확")

    has_precise_lot = bool(input_tokens.get("li") and input_tokens.get("bun"))
    sigungu_ok = bool(input_tokens.get("sigungu") and input_tokens.get("sigungu") == cand_tokens.get("sigungu"))
    emd_ok = bool(input_tokens.get("emd") and input_tokens.get("emd") == cand_tokens.get("emd"))
    li_ok = bool(input_tokens.get("li") and input_tokens.get("li") == cand_tokens.get("li"))
    bun_ok = bool(input_tokens.get("bun") and input_tokens.get("bun") == cand_tokens.get("bun"))

    # 자동확정 기준: 명확한 구조 일치가 있어야 함.
    auto_confirmable = False
    if has_precise_lot and li_ok and bun_ok and (sigungu_ok or emd_ok):
        auto_confirmable = True
    if input_tokens.get("sigungu") and input_tokens.get("li") and input_tokens.get("bun"):
        auto_confirmable = sigungu_ok and li_ok and bun_ok

    if not auto_confirmable:
        if li_ok and bun_ok and not sigungu_ok and not emd_ok:
            reasons.append("리+지번만 일치하여 자동확정금지")
        else:
            reasons.append("구조일치근거부족")

    return score, ", ".join(reasons), auto_confirmable


def safe_get(dct: Dict[str, Any], *path: str, default: Any = None) -> Any:
    cur: Any = dct
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return default
        cur = cur[p]
    return cur


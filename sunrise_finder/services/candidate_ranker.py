# -*- coding: utf-8 -*-
"""다중 API 후보 점수화/선정 로직."""
from __future__ import annotations

import math
import re
from typing import Iterable, List, Tuple

from ..constants import CONFIDENCE_AUTO_CONFIRM_THRESHOLD, MAX_AUTO_CONFIRM_DISTANCE_M
from ..models import ProviderCandidate
from ..utils.text import candidate_score_and_reason, extract_structural_tokens, normalize_address_text

PROVIDER_BASE_SCORE = {
    "VWorld": 28,
    "JUSO": 22,
    "PUBLIC_DATA": 10,
    "Kakao": 16,
    "TMAP": 16,
}

TYPE_SCORE = {
    "address": 18,
    "geocoding": 18,
    "keyword": 10,
    "poi": 8,
    "reverse": 8,
}

ADDRESS_HINT_RE = re.compile(r"(특별시|광역시|특별자치시|특별자치도|[가-힣]+도|[가-힣]+시|[가-힣]+군|[가-힣]+구|[가-힣]+읍|[가-힣]+면|[가-힣]+동|[가-힣]+리|\d+\s*-\s*\d*|\d+번지?)")
POI_HINT_RE = re.compile(r"(시청|군청|구청|주민센터|행정복지센터|학교|초등학교|중학교|고등학교|대학교|병원|공원|역|터미널|공항|항|항만|교|교량|대교|IC|JC|산업단지|농공단지|마을회관|펌프장|정수장|하수처리장|환경공단|아파트|빌딩|센터|시장|박물관|도서관)")


def _norm_compact(text: str) -> str:
    compact = re.sub(r"\s+", "", normalize_address_text(text or "")).lower()
    # 행정기관의 공식 명칭(서울특별시청)과 통상 검색어(서울시청)를 같은 의미로 본다.
    compact = compact.replace("특별자치시청", "시청").replace("특별시청", "시청").replace("광역시청", "시청")
    compact = compact.replace("특별자치도청", "도청").replace("특별자치도청", "도청")
    return compact


def _keyword_overlap_score(query: str, target: str) -> int:
    q = _norm_compact(query)
    t = _norm_compact(target)
    if not q or not t:
        return 0
    if q == t:
        return 24
    if q in t or t in q:
        return 18
    parts = [p for p in re.split(r"[^0-9a-zA-Z가-힣]+", normalize_address_text(query)) if len(p) >= 2]
    if not parts:
        return 0
    matched = sum(1 for p in parts if _norm_compact(p) in t)
    if matched == len(parts):
        return 16
    if matched:
        return min(12, matched * 5)
    return 0


def is_likely_poi_query(input_value: str) -> bool:
    """정식 지번/도로명주소보다 시설명·장소명 검색에 가까운 입력인지 판단한다."""
    text = normalize_address_text(input_value)
    tokens = extract_structural_tokens(text)
    has_lot = bool(tokens.get("li") and tokens.get("bun"))
    if has_lot:
        return False
    if POI_HINT_RE.search(text):
        return True
    # 행정구역 힌트가 거의 없고 숫자 지번도 없으면 POI형으로 본다.
    return not bool(ADDRESS_HINT_RE.search(text)) and len(text.replace(" ", "")) >= 3


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def max_pair_distance_m(candidates: Iterable[ProviderCandidate]) -> float:
    pts = [c.xy_tuple() for c in candidates if c.xy_tuple()]
    pts = [p for p in pts if p]
    if len(pts) < 2:
        return 0.0
    max_dist = 0.0
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            max_dist = max(max_dist, haversine_m(pts[i][0], pts[i][1], pts[j][0], pts[j][1]))
    return max_dist


def score_provider_candidate(input_value: str, cand: ProviderCandidate) -> Tuple[int, str]:
    score = PROVIDER_BASE_SCORE.get(cand.provider, 8) + TYPE_SCORE.get(cand.candidate_type, 0)
    reasons: List[str] = [f"{cand.provider}/{cand.candidate_type}"]
    display = cand.display_address()
    poi_query = is_likely_poi_query(input_value)

    if display:
        # 기존 JUSO 후보 구조 평가 함수를 재사용하기 위해 얇은 어댑터를 만든다.
        class _Adapter:
            road_addr = cand.road_address
            jibun_addr = cand.jibun_address or cand.address
        structural_score, structural_reason, auto = candidate_score_and_reason(input_value, _Adapter())
        score += min(structural_score * 3, 30)
        if structural_reason:
            reasons.append(structural_reason)
        if auto:
            score += 16
            reasons.append("주소구조자동확정근거")

    # 시설명/POI형 입력은 지번 구조점수가 낮으므로 장소명 일치도를 별도 반영한다.
    name_match_score = max(
        _keyword_overlap_score(input_value, cand.name),
        _keyword_overlap_score(input_value, display),
    )
    if name_match_score:
        score += name_match_score
        reasons.append(f"명칭일치+{name_match_score}")

    if poi_query and cand.candidate_type in {"keyword", "poi"}:
        score += 22
        reasons.append("POI형입력_장소검색가점")
    if poi_query and cand.name:
        score += 8
        reasons.append("POI명칭보유")
    if poi_query and (cand.road_address or cand.jibun_address or cand.address):
        score += 6
        reasons.append("POI주소보유")

    tokens = extract_structural_tokens(input_value)
    cand_tokens = extract_structural_tokens(display)
    if tokens.get("li") and tokens.get("li") == cand_tokens.get("li"):
        score += 8
        reasons.append("리일치")
    if tokens.get("bun") and tokens.get("bun") == cand_tokens.get("bun"):
        score += 8
        reasons.append("본번일치")
    if cand.legal_dong_validation and "후보" in cand.legal_dong_validation:
        score += 8
        reasons.append("법정동검증후보")
    if cand.xy_tuple():
        score += 10
        reasons.append("좌표보유")
    cand.score = max(0, min(score, 100))
    cand.reason = "; ".join(reasons)
    return cand.score, cand.reason




def _poi_top_cluster(candidates: List[ProviderCandidate], radius_m: float = 300.0) -> tuple[int, set[str]]:
    """최상위 POI 후보 주변의 후보/공급자 합의 정도를 계산한다."""
    if not candidates:
        return 0, set()
    top_xy = candidates[0].xy_tuple()
    if not top_xy:
        return 0, set()
    count = 0
    providers: set[str] = set()
    for cand in candidates[:10]:
        xy = cand.xy_tuple()
        if not xy:
            continue
        if haversine_m(top_xy[0], top_xy[1], xy[0], xy[1]) <= radius_m:
            count += 1
            providers.add(cand.provider)
    return count, providers

def select_representative(input_value: str, candidates: List[ProviderCandidate]) -> Tuple[ProviderCandidate | None, str, float]:
    if not candidates:
        return None, "후보 없음", 0.0
    for cand in candidates:
        score_provider_candidate(input_value, cand)
    candidates.sort(key=lambda c: (-c.score, c.candidate_no))
    max_dist = max_pair_distance_m(candidates[:5])
    top = candidates[0]
    top.selected = False
    poi_query = is_likely_poi_query(input_value)

    if poi_query:
        cluster_count, cluster_providers = _poi_top_cluster(candidates)
        compact_query = _norm_compact(input_value)
        exact_name = bool(compact_query and compact_query == _norm_compact(top.name))
        second_score = candidates[1].score if len(candidates) > 1 else 0
        score_margin = top.score - second_score
        # 서울시청·경복궁처럼 동일 장소를 Kakao/TMAP가 함께 반환하면,
        # 다른 지역의 동명 후보가 멀리 있어도 최상위 근접 클러스터를 자동확정한다.
        if top.score >= CONFIDENCE_AUTO_CONFIRM_THRESHOLD and (
            len(cluster_providers) >= 2 or
            (exact_name and (len(candidates) == 1 or score_margin >= 8))
        ):
            top.selected = True
            providers = ",".join(sorted(cluster_providers)) or top.provider
            return top, (
                f"POI형 최상위 후보 신뢰도 {top.score}점, 300m 내 "
                f"{cluster_count}건/{providers} 합의"
            ), max_dist

    if top.score >= CONFIDENCE_AUTO_CONFIRM_THRESHOLD and (max_dist == 0 or max_dist <= MAX_AUTO_CONFIRM_DISTANCE_M or len(candidates) == 1):
        top.selected = True
        profile = "POI형" if poi_query else "주소형"
        return top, f"{profile} 후보 신뢰도 {top.score}점, 후보간 최대거리 {max_dist:.1f}m", max_dist
    if len(candidates) == 1 and top.score >= (62 if poi_query else 65):
        top.selected = True
        profile = "POI형" if poi_query else "주소형"
        return top, f"단일 {profile} 보조 후보 신뢰도 {top.score}점", max_dist
    return None, f"대표 후보 자동확정 기준 미달: 최고 {top.score}점, 후보간 최대거리 {max_dist:.1f}m", max_dist

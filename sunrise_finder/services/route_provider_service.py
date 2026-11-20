# -*- coding: utf-8 -*-
"""자동차 경로 공급자 체인: 카카오모빌리티 → 네이버(준비/기본 비활성) → TMAP."""
from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

from ..clients.kakao_mobility import KakaoMobilityClient
from ..clients.naver_directions import NaverDirectionsClient
from ..clients.tmap import TMapClient
from ..models import ApiLog
from .api_quota_service import api_quota_service


DEFAULT_ROUTE_PROVIDER_ORDER = ("KAKAO_MOBILITY", "NAVER", "TMAP")
PROVIDER_LABELS = {"KAKAO_MOBILITY": "카카오모빌리티", "NAVER": "네이버", "TMAP": "TMAP"}
PROVIDER_MAX_WAYPOINTS = {"KAKAO_MOBILITY": 30, "NAVER": 15, "TMAP": 5}
PROVIDER_QUOTA_KEYS = {"KAKAO_MOBILITY": "KAKAO_ROUTE", "NAVER": "NAVER_ROUTE", "TMAP": "TMAP_ROUTE"}


def normalize_route_keys(route_keys: Dict[str, Any] | None = None, tmap_key: str = "") -> Dict[str, Any]:
    keys = dict(route_keys or {})
    if tmap_key and not keys.get("TMAP_APP_KEY"):
        keys["TMAP_APP_KEY"] = tmap_key
    keys.setdefault("KAKAO_REST_API_KEY", "")
    keys.setdefault("NAVER_MAPS_API_KEY_ID", "")
    keys.setdefault("NAVER_MAPS_API_KEY", "")
    keys.setdefault("NAVER_ROUTE_ENABLED", False)
    keys.setdefault("TMAP_APP_KEY", "")
    return keys


def primary_quota_provider(route_keys: Dict[str, Any] | None = None) -> str:
    keys = normalize_route_keys(route_keys)
    if keys.get("KAKAO_REST_API_KEY"):
        return "KAKAO_ROUTE"
    if keys.get("NAVER_ROUTE_ENABLED") and keys.get("NAVER_MAPS_API_KEY_ID") and keys.get("NAVER_MAPS_API_KEY"):
        return "NAVER_ROUTE"
    return "TMAP_ROUTE"


def primary_max_waypoints(route_keys: Dict[str, Any] | None = None) -> int:
    provider = primary_quota_provider(route_keys)
    return 30 if provider == "KAKAO_ROUTE" else (15 if provider == "NAVER_ROUTE" else 5)


class RouteProviderChainClient:
    """공급자별 제약을 숨기고 공통 ``route_car`` 계약을 제공한다."""

    def __init__(self, route_keys: Dict[str, Any] | None = None) -> None:
        self.keys = normalize_route_keys(route_keys)

    @staticmethod
    def _split_sequence(start: Dict[str, Any], end: Dict[str, Any], waypoints: Sequence[Dict[str, Any]], max_waypoints: int):
        sequence = [start] + list(waypoints or []) + [end]
        if len(sequence) < 2:
            return []
        out = []
        idx = 0
        max_edges = max(1, int(max_waypoints) + 1)
        last = len(sequence) - 1
        while idx < last:
            end_idx = min(last, idx + max_edges)
            out.append((sequence[idx], sequence[idx + 1:end_idx], sequence[end_idx]))
            idx = end_idx
        return out

    @staticmethod
    def _add_number(current: Any, value: Any) -> str:
        try: a = float(current or 0)
        except Exception: a = 0.0
        try: b = float(value or 0)
        except Exception: b = 0.0
        total = a + b
        return str(int(total)) if abs(total - int(total)) < 0.0001 else f"{total:.2f}"

    @classmethod
    def _aggregate(cls, target: Dict[str, Any], result: Dict[str, Any], segment_no: int) -> None:
        summary = result.get("summary") or {}
        agg = target.setdefault("summary", {"total_distance_m": "", "total_duration_sec": "", "toll_cost": "", "taxi_fare": ""})
        for key in ("total_distance_m", "total_duration_sec", "toll_cost", "taxi_fare"):
            agg[key] = cls._add_number(agg.get(key), summary.get(key))
        geometry = target.setdefault("geometry", [])
        path = result.get("geometry") or []
        for pair in path:
            if not geometry or geometry[-1] != pair:
                geometry.append(pair)
        for segment in result.get("segments") or []:
            item = dict(segment)
            item["segment_no"] = segment_no
            target.setdefault("segments", []).append(item)

    def _client_for(self, provider: str):
        if provider == "KAKAO_MOBILITY":
            return KakaoMobilityClient(self.keys.get("KAKAO_REST_API_KEY", ""))
        if provider == "NAVER":
            return NaverDirectionsClient(
                self.keys.get("NAVER_MAPS_API_KEY_ID", ""),
                self.keys.get("NAVER_MAPS_API_KEY", ""),
                enabled=bool(self.keys.get("NAVER_ROUTE_ENABLED", False)),
            )
        return TMapClient(self.keys.get("TMAP_APP_KEY", ""))

    def _available(self, provider: str) -> Tuple[bool, str]:
        if provider == "KAKAO_MOBILITY":
            return bool(self.keys.get("KAKAO_REST_API_KEY")), "Kakao REST API 키 없음"
        if provider == "NAVER":
            if not self.keys.get("NAVER_ROUTE_ENABLED"):
                return False, "코드 준비 상태·기본 비활성"
            return bool(self.keys.get("NAVER_MAPS_API_KEY_ID") and self.keys.get("NAVER_MAPS_API_KEY")), "NAVER Maps 인증정보 없음"
        return bool(self.keys.get("TMAP_APP_KEY")), "TMAP APP KEY 없음"

    def route_car(self, start: Dict[str, Any], end: Dict[str, Any], waypoints: Sequence[Dict[str, Any]] | None = None, route_option: str = "최소시간 우선", row_id: int = 0):
        all_logs: List[ApiLog] = []
        waypoints = list(waypoints or [])
        for provider in DEFAULT_ROUTE_PROVIDER_ORDER:
            available, reason = self._available(provider)
            label = PROVIDER_LABELS[provider]
            if not available:
                all_logs.append(ApiLog(row_id, "경로 공급자 선택", label, "사용 가능 여부", "SKIPPED", 0, "", reason))
                continue
            client = self._client_for(provider)
            chunks = self._split_sequence(start, end, waypoints, PROVIDER_MAX_WAYPOINTS[provider])
            aggregate: Dict[str, Any] = {"summary": {}, "geometry": [], "segments": []}
            provider_ok = True
            for segment_no, (seg_start, seg_waypoints, seg_end) in enumerate(chunks, start=1):
                result, logs = client.route_car(seg_start, seg_end, list(seg_waypoints), route_option=route_option, row_id=segment_no)
                all_logs.extend(logs)
                if not result:
                    provider_ok = False
                    break
                self._aggregate(aggregate, result, segment_no)
            if provider_ok and (aggregate.get("geometry") or aggregate.get("summary", {}).get("total_distance_m")):
                aggregate.update({"provider": label, "provider_code": provider, "segment_count": len(chunks), "used_waypoint_count": len(waypoints)})
                all_logs.append(ApiLog(row_id, "경로 공급자 확정", label, f"우선순위 {DEFAULT_ROUTE_PROVIDER_ORDER.index(provider)+1}", "SELECTED", 1, label, ""))
                return aggregate, all_logs
            current_index = DEFAULT_ROUTE_PROVIDER_ORDER.index(provider)
            has_next_provider = any(
                self._available(next_provider)[0]
                for next_provider in DEFAULT_ROUTE_PROVIDER_ORDER[current_index + 1:]
            )
            if has_next_provider:
                api_quota_service().record_fallback(
                    PROVIDER_QUOTA_KEYS.get(provider, provider), "route_provider_fallback"
                )
                all_logs.append(ApiLog(
                    row_id, "경로 공급자 전환", label, "경로 실패", "FALLBACK", 0, "",
                    "최종 경로 실패 시 다음 사용 가능 공급자로 1회 전환합니다."
                ))
            else:
                all_logs.append(ApiLog(
                    row_id, "경로 공급자 종료", label, "경로 실패", "FAILED", 0, "",
                    "사용 가능한 다음 공급자가 없어 자동 전환을 종료합니다."
                ))
        return None, all_logs

# -*- coding: utf-8 -*-
"""경로 API 호출량 최적화 정책과 프로세스 메모리 캐시."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import threading
import time
from typing import Iterable, Sequence

from ..models import ApiLog, MapMarker, RoutePlan

ROUTE_MODE_FAST = "fast"
ROUTE_MODE_PRECISE = "precise"
ROUTE_MODE_MANUAL = "manual"
VALID_ROUTE_MODES = {ROUTE_MODE_FAST, ROUTE_MODE_PRECISE, ROUTE_MODE_MANUAL}
ROUTE_MODE_LABELS = {
    ROUTE_MODE_FAST: "빠른 분석",
    ROUTE_MODE_PRECISE: "정밀 비교",
    ROUTE_MODE_MANUAL: "사용자 지정 순서",
}


def normalize_route_mode(value: str | None) -> str:
    mode = str(value or ROUTE_MODE_FAST).strip().lower()
    return mode if mode in VALID_ROUTE_MODES else ROUTE_MODE_FAST


def team_has_manual_order(markers: Iterable[MapMarker], team: str) -> bool:
    members = [m for m in markers if m.visible and m.role != "제외" and m.team == team]
    return any(
        m.role == "경유지" and int(getattr(m, "waypoint_order", 0) or 0) > 0
        for m in members
    )


def expected_route_calls(
    markers: Iterable[MapMarker],
    teams: Sequence[str],
    mode: str,
    *,
    max_waypoints: int,
) -> int:
    """최종 공급자 기준 예상 물리 경로 요청 수.

    빠른/사용자 지정은 팀별 최종 경로 1개만 요청한다. 정밀 비교는 로컬 상위
    후보 최대 2개를 요청한다. 경유지 상한을 넘는 팀은 세그먼트 수를 반영한다.
    """
    mode = normalize_route_mode(mode)
    total = 0
    marker_list = list(markers)
    max_edges = max(1, int(max_waypoints or 1) + 1)
    candidate_multiplier = 2 if mode == ROUTE_MODE_PRECISE else 1
    for team in teams:
        count = sum(
            1 for marker in marker_list
            if marker.visible and marker.role != "제외" and marker.team == team
            and marker.x not in (None, "") and marker.y not in (None, "")
        )
        if count < 2:
            continue
        segment_count = max(1, (count - 1 + max_edges - 1) // max_edges)
        total += segment_count * candidate_multiplier
    return total


def _provider_signature(route_keys: dict | None) -> dict[str, bool]:
    keys = dict(route_keys or {})
    return {
        "kakao": bool(keys.get("KAKAO_REST_API_KEY")),
        "naver": bool(keys.get("NAVER_ROUTE_ENABLED") and keys.get("NAVER_MAPS_API_KEY_ID") and keys.get("NAVER_MAPS_API_KEY")),
        "tmap": bool(keys.get("TMAP_APP_KEY")),
    }


def route_fingerprint(
    team: str,
    sequence: Sequence[MapMarker],
    route_option: str,
    route_keys: dict | None,
) -> str:
    points = []
    for marker in sequence:
        try:
            x = round(float(marker.x), 7)
            y = round(float(marker.y), 7)
        except Exception:
            x, y = str(marker.x or ""), str(marker.y or "")
        points.append([str(marker.point_id), x, y, str(marker.role), int(getattr(marker, "waypoint_order", 0) or 0)])
    payload = {
        "team": str(team),
        "route_option": str(route_option),
        "points": points,
        "providers": _provider_signature(route_keys),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class _RouteCacheEntry:
    expires_at: float
    plan: RoutePlan
    logs: list[ApiLog]


class RoutePlanMemoryCache:
    """교통 신선도를 유지하는 5분 프로세스 메모리 캐시."""

    TTL_SECONDS = 5 * 60
    MAX_ENTRIES = 256

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: dict[str, _RouteCacheEntry] = {}

    def get(self, key: str) -> tuple[RoutePlan, list[ApiLog]] | None:
        now = time.monotonic()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                self._items.pop(key, None)
                return None
            return deepcopy(entry.plan), deepcopy(entry.logs)

    def put(self, key: str, plan: RoutePlan, logs: list[ApiLog]) -> None:
        if plan.status not in {"경로조회성공", "경로요약성공", "부분성공"}:
            return
        now = time.monotonic()
        with self._lock:
            expired = [cache_key for cache_key, row in self._items.items() if row.expires_at <= now]
            for cache_key in expired:
                self._items.pop(cache_key, None)
            if len(self._items) >= self.MAX_ENTRIES:
                oldest = sorted(self._items.items(), key=lambda pair: pair[1].expires_at)[: max(1, self.MAX_ENTRIES // 4)]
                for cache_key, _row in oldest:
                    self._items.pop(cache_key, None)
            self._items[key] = _RouteCacheEntry(now + self.TTL_SECONDS, deepcopy(plan), deepcopy(logs))

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


_ROUTE_CACHE = RoutePlanMemoryCache()


def route_plan_memory_cache() -> RoutePlanMemoryCache:
    return _ROUTE_CACHE

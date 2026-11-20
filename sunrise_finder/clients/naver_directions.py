# -*- coding: utf-8 -*-
"""NAVER Cloud Maps Directions 클라이언트(코드 준비 상태).

v2.0.0에서는 결제수단 미등록 정책에 따라 기본 비활성이다. 향후 Maps Application의
인증정보를 등록하고 ``NAVER_ROUTE_ENABLED``를 켜면 공급자 체인 중간 단계로 활성화한다.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ..models import ApiLog
from .http_util import request_with_retry, timeout_for_provider


class NaverDirectionsClient:
    DIRECTIONS5_URL = "https://naveropenapi.apigw.ntruss.com/map-direction/v1/driving"
    DIRECTIONS15_URL = "https://naveropenapi.apigw.ntruss.com/map-direction-15/v1/driving"
    MAX_WAYPOINTS = 15

    def __init__(self, api_key_id: str, api_key: str, *, enabled: bool = False, request_timeout=None, max_retries: int = 1) -> None:
        self.api_key_id = str(api_key_id or "").strip()
        self.api_key = str(api_key or "").strip()
        self.enabled = bool(enabled)
        self.request_timeout = timeout_for_provider("NAVER_ROUTE", request_timeout)
        self.max_retries = max(0, int(max_retries))

    @staticmethod
    def _option(route_option: str) -> str:
        value = str(route_option or "")
        if "무료" in value:
            return "traavoidtoll"
        if "거리" in value:
            return "traoptimal"
        if "고속" in value:
            return "trafast"
        return "trafast"

    @staticmethod
    def _point(point: Dict[str, Any]) -> str:
        return f"{float(point.get('x'))},{float(point.get('y'))}"

    @classmethod
    def _parse(cls, data: Dict[str, Any], option: str) -> Dict[str, Any]:
        routes = (data.get("route") or {}).get(option) or []
        if not routes:
            for value in (data.get("route") or {}).values():
                if isinstance(value, list) and value:
                    routes = value
                    break
        route = routes[0] if routes else {}
        summary_raw = route.get("summary") or {}
        path = []
        for pair in route.get("path") or []:
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                try:
                    path.append([float(pair[0]), float(pair[1])])
                except Exception:
                    pass
        segments = []
        for section in route.get("section") or []:
            start_idx = max(0, int(section.get("pointIndex", 0) or 0))
            count = max(0, int(section.get("pointCount", 0) or 0))
            section_path = path[start_idx:start_idx + count] if count else []
            if len(section_path) >= 2:
                segments.append({
                    "path": section_path,
                    "traffic": section.get("congestion", ""),
                    "distance_m": section.get("distance", ""),
                    "duration_sec": section.get("duration", ""),
                    "road_name": section.get("name", ""),
                    "description": section.get("name", ""),
                    "turn_type": "",
                })
        if not segments and len(path) >= 2:
            segments = [{"path": path, "traffic": "", "distance_m": summary_raw.get("distance", ""), "duration_sec": summary_raw.get("duration", ""), "road_name": "", "description": "", "turn_type": ""}]
        return {
            "summary": {
                "total_distance_m": summary_raw.get("distance", ""),
                "total_duration_sec": summary_raw.get("duration", ""),
                "toll_cost": summary_raw.get("tollFare", ""),
                "taxi_fare": summary_raw.get("taxiFare", ""),
            },
            "geometry": path,
            "segments": segments,
        }

    def route_car(self, start: Dict[str, Any], end: Dict[str, Any], waypoints: Optional[List[Dict[str, Any]]] = None, route_option: str = "최소시간 우선", row_id: int = 0) -> Tuple[Optional[Dict[str, Any]], List[ApiLog]]:
        waypoints = list(waypoints or [])
        if not self.enabled:
            return None, [ApiLog(row_id, "네이버 Directions", "네이버", "비활성", "DISABLED_READY", 0, "", "v2.0.0에서는 코드만 준비하고 기본 비활성화했습니다.")]
        if not (self.api_key_id and self.api_key):
            return None, [ApiLog(row_id, "네이버 Directions", "네이버", "키 확인", "NO_KEY", 0, "", "NAVER Maps API Key ID/API Key가 없습니다.")]
        if len(waypoints) > self.MAX_WAYPOINTS:
            return None, [ApiLog(row_id, "네이버 Directions", "네이버", f"경유지 {len(waypoints)}건", "WAYPOINT_LIMIT", 0, "", "Directions 15 상한을 초과했습니다.")]
        option = self._option(route_option)
        url = self.DIRECTIONS5_URL if len(waypoints) <= 5 else self.DIRECTIONS15_URL
        params = {"start": self._point(start), "goal": self._point(end), "option": option}
        if waypoints:
            params["waypoints"] = "|".join(self._point(wp) for wp in waypoints)
        headers = {"X-NCP-APIGW-API-KEY-ID": self.api_key_id, "X-NCP-APIGW-API-KEY": self.api_key}
        try:
            response = request_with_retry("GET", url, params=params, headers=headers, timeout=self.request_timeout, max_retries=self.max_retries, provider="NAVER_ROUTE", operation="directions", use_cache=True)
            status_code = int(getattr(response, "status_code", 0) or 0)
            data = response.json() if status_code == 200 else {}
            parsed = self._parse(data or {}, option)
            ok = bool(parsed.get("geometry") or parsed.get("summary", {}).get("total_distance_m"))
            log = ApiLog(row_id, "네이버 Directions", "네이버", f"경유지 {len(waypoints)}건 / {route_option}", "OK" if ok else f"HTTP_{status_code or 'ERROR'}", 1 if ok else 0, f"거리={parsed.get('summary',{}).get('total_distance_m','')}, 시간={parsed.get('summary',{}).get('total_duration_sec','')}", "" if ok else "경로 결과가 없습니다.")
            if not ok:
                return None, [log]
            return {"raw": data, **parsed, "provider": "네이버", "used_waypoint_count": len(waypoints)}, [log]
        except Exception as exc:
            return None, [ApiLog(row_id, "네이버 Directions", "네이버", "요청", "ERROR", 0, "", str(exc))]

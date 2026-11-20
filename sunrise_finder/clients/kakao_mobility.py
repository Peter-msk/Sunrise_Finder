# -*- coding: utf-8 -*-
"""카카오모빌리티 자동차 길찾기 클라이언트.

기존 Kakao Developers REST API 키를 재사용한다. 결과는 TMAP/네이버와 같은
Sunrise Finder 경로 공통 계약(summary, geometry, segments)으로 정규화한다.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ..models import ApiLog
from .http_util import request_with_retry, timeout_for_provider


class KakaoMobilityClient:
    BASE_URL = "https://apis-navi.kakaomobility.com"
    MAX_WAYPOINTS = 30

    def __init__(self, rest_api_key: str, request_timeout=None, max_retries: int = 1) -> None:
        self.api_key = str(rest_api_key or "").strip()
        self.request_timeout = timeout_for_provider("KAKAO_ROUTE", request_timeout)
        self.max_retries = max(0, int(max_retries))

    @staticmethod
    def _priority(route_option: str) -> str:
        value = str(route_option or "")
        if "거리" in value:
            return "DISTANCE"
        if "시간" in value:
            return "TIME"
        return "RECOMMEND"

    @staticmethod
    def _point_string(point: Dict[str, Any]) -> str:
        x, y = float(point.get("x")), float(point.get("y"))
        name = str(point.get("name") or "").strip()
        return f"{x},{y}" + (f",name={name}" if name else "")

    @staticmethod
    def _point_object(point: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "name": str(point.get("name") or ""),
            "x": float(point.get("x")),
            "y": float(point.get("y")),
        }

    @staticmethod
    def _dedupe_append(target: List[List[float]], path: List[List[float]]) -> None:
        for pair in path:
            if not target or target[-1] != pair:
                target.append(pair)

    @classmethod
    def _parse_route_response(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        routes = data.get("routes") or []
        if isinstance(routes, dict):
            routes = [routes]
        route = routes[0] if routes else {}
        summary_raw = route.get("summary") or {}
        fare = summary_raw.get("fare") or {}
        summary = {
            "total_distance_m": summary_raw.get("distance", ""),
            "total_duration_sec": summary_raw.get("duration", ""),
            "toll_cost": fare.get("toll", ""),
            "taxi_fare": fare.get("taxi", ""),
        }
        geometry: List[List[float]] = []
        segments: List[Dict[str, Any]] = []
        for section_no, section in enumerate(route.get("sections") or [], start=1):
            for road in section.get("roads") or []:
                vertices = road.get("vertexes") or []
                path: List[List[float]] = []
                for idx in range(0, len(vertices) - 1, 2):
                    try:
                        path.append([float(vertices[idx]), float(vertices[idx + 1])])
                    except Exception:
                        continue
                if len(path) < 2:
                    continue
                cls._dedupe_append(geometry, path)
                segments.append({
                    "path": path,
                    "traffic": road.get("traffic_speed", road.get("traffic_state", "")),
                    "distance_m": road.get("distance", ""),
                    "duration_sec": road.get("duration", ""),
                    "road_name": road.get("name", ""),
                    "description": road.get("name", ""),
                    "turn_type": "",
                    "section_no": section_no,
                })
        return {
            "summary": summary,
            "geometry": geometry,
            "segments": segments,
            "route_count": len(routes),
        }

    def route_car(
        self,
        start: Dict[str, Any],
        end: Dict[str, Any],
        waypoints: Optional[List[Dict[str, Any]]] = None,
        route_option: str = "최소시간 우선",
        row_id: int = 0,
    ) -> Tuple[Optional[Dict[str, Any]], List[ApiLog]]:
        waypoints = list(waypoints or [])
        if not self.api_key:
            return None, [ApiLog(row_id, "카카오모빌리티 자동차경로", "카카오모빌리티", "키 확인", "NO_KEY", 0, "", "Kakao REST API 키가 없습니다.")]
        if len(waypoints) > self.MAX_WAYPOINTS:
            return None, [ApiLog(row_id, "카카오모빌리티 자동차경로", "카카오모빌리티", f"경유지 {len(waypoints)}건", "WAYPOINT_LIMIT", 0, "", "한 요청의 경유지 상한 30개를 초과했습니다.")]
        try:
            headers = {"Authorization": f"KakaoAK {self.api_key}", "Content-Type": "application/json"}
            if len(waypoints) <= 5:
                params = {
                    "origin": self._point_string(start),
                    "destination": self._point_string(end),
                    "priority": self._priority(route_option),
                    "alternatives": "false",
                    "road_details": "true",
                }
                if waypoints:
                    params["waypoints"] = "|".join(self._point_string(wp) for wp in waypoints)
                response = request_with_retry(
                    "GET", self.BASE_URL + "/v1/directions", params=params, headers=headers,
                    timeout=self.request_timeout, max_retries=self.max_retries,
                    provider="KAKAO_ROUTE", operation="directions", use_cache=True,
                )
            else:
                payload = {
                    "origin": self._point_object(start),
                    "destination": self._point_object(end),
                    "waypoints": [self._point_object(wp) for wp in waypoints],
                    "priority": self._priority(route_option),
                    "alternatives": False,
                    "road_details": True,
                }
                response = request_with_retry(
                    "POST", self.BASE_URL + "/v1/waypoints/directions", json=payload, headers=headers,
                    timeout=self.request_timeout, max_retries=self.max_retries,
                    provider="KAKAO_ROUTE", operation="waypoints_directions", use_cache=True,
                )
            status_code = int(getattr(response, "status_code", 0) or 0)
            data = response.json() if status_code == 200 else {}
            parsed = self._parse_route_response(data or {})
            ok = bool(parsed.get("geometry") or parsed.get("summary", {}).get("total_distance_m"))
            status = "OK" if ok else f"HTTP_{status_code or 'ERROR'}"
            memo = "" if ok else str((data or {}).get("msg") or (data or {}).get("message") or "경로 결과가 없습니다.")
            log = ApiLog(
                row_id, "카카오모빌리티 자동차경로", "카카오모빌리티",
                f"{start.get('name','시점')} → {end.get('name','종점')} / 경유지 {len(waypoints)}건 / {route_option}",
                status, 1 if ok else 0,
                f"거리={parsed.get('summary',{}).get('total_distance_m','')}, 시간={parsed.get('summary',{}).get('total_duration_sec','')}",
                memo,
            )
            if not ok:
                return None, [log]
            return {"raw": data, **parsed, "provider": "카카오모빌리티", "used_waypoint_count": len(waypoints)}, [log]
        except Exception as exc:
            return None, [ApiLog(row_id, "카카오모빌리티 자동차경로", "카카오모빌리티", "요청", "ERROR", 0, "", str(exc))]

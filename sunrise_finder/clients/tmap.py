# -*- coding: utf-8 -*-
"""TMAP API 클라이언트.

TMAP은 선택형 보조 엔진으로 사용한다. API 오류나 키 누락은 전체 검색 실패로 전파하지 않는다.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

from ..constants import DEFAULT_DELAY_SECONDS, HTTP_MAX_RETRIES, REQUEST_TIMEOUT
from ..models import ApiLog, ProviderCandidate
from ..utils.text import safe_get
from .http_util import request_with_retry, timeout_for_provider


TMAP_ROUTE_OPTION_CODES = {
    "티맵추천": "0",
    "무료도로 우선": "1",
    "최소시간 우선": "2",
    "고속도로 우선": "4",
    "최단거리 우선": "10",
}


class TMapClient:
    def __init__(
        self,
        app_key: str,
        delay_seconds: float = DEFAULT_DELAY_SECONDS,
        request_timeout: int = REQUEST_TIMEOUT,
        max_retries: int = HTTP_MAX_RETRIES,
    ):
        self.api_key = app_key
        self.delay_seconds = delay_seconds
        self.request_timeout = timeout_for_provider("TMAP_POI", request_timeout)
        self.route_timeout = timeout_for_provider("TMAP_ROUTE", request_timeout)
        self.max_retries = max(0, int(max_retries))
        self.base_url = "https://apis.openapi.sk.com/tmap"

    def _headers(self, json_body: bool = False) -> Dict[str, str]:
        headers = {"appKey": self.api_key}
        if json_body:
            headers.update({"Accept": "application/json", "Content-Type": "application/json"})
        return headers

    def _get_json(self, path: str, params: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str, str]:
        if requests is None:
            return None, "ERROR", "requests 패키지가 없습니다."
        if not self.api_key:
            return None, "NO_KEY", "TMAP APP KEY가 없습니다."
        params = dict(params)
        params.setdefault("version", "1")
        params.setdefault("format", "json")
        try:
            time.sleep(self.delay_seconds)
            resp = request_with_retry(
                "GET", self.base_url + path, params=params, headers=self._headers(),
                timeout=self.request_timeout, max_retries=self.max_retries,
                provider="TMAP_POI" if "/pois" in path.lower() else "TMAP_GEOCODE", operation=path,
            )
            status = f"HTTP {resp.status_code}"
            if resp.status_code != 200:
                return None, status, resp.text[:500]
            return resp.json(), status, ""
        except Exception as exc:
            return None, "EXCEPTION", str(exc)

    def _post_json(self, path: str, payload: Dict[str, Any], params: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Dict[str, Any]], str, str]:
        if requests is None:
            return None, "ERROR", "requests 패키지가 없습니다."
        if not self.api_key:
            return None, "NO_KEY", "TMAP APP KEY가 없습니다."
        q = dict(params or {})
        q.setdefault("version", "1")
        q.setdefault("format", "json")
        try:
            time.sleep(self.delay_seconds)
            timeout = self.route_timeout if "/routes" in path.lower() else self.request_timeout
            resp = request_with_retry(
                "POST",
                self.base_url + path,
                params=q,
                json=payload,
                headers=self._headers(json_body=True),
                timeout=timeout,
                max_retries=self.max_retries,
                provider="TMAP_ROUTE" if "/routes" in path.lower() else "TMAP_GEOCODE", operation=path + ":json",
            )
            status = f"HTTP {resp.status_code}"
            if resp.status_code != 200:
                # 일부 TMAP 엔드포인트/계정 설정은 form-urlencoded를 요구하는 경우가 있어 1회 fallback한다.
                try:
                    resp2 = request_with_retry(
                        "POST",
                        self.base_url + path,
                        params=q,
                        data=payload,
                        headers=self._headers(json_body=False),
                        timeout=timeout,
                        max_retries=self.max_retries,
                        provider="TMAP_ROUTE" if "/routes" in path.lower() else "TMAP_GEOCODE", operation=path + ":form_fallback",
                    )
                    status2 = f"HTTP {resp2.status_code}"
                    if resp2.status_code == 200:
                        return resp2.json(), status2, ""
                    return None, f"{status} / FORM {status2}", (resp.text[:250] + " | " + resp2.text[:250])[:500]
                except Exception as exc2:
                    return None, status, (resp.text[:350] + f" | fallback={exc2}")[:500]
            return resp.json(), status, ""
        except Exception as exc:
            return None, "EXCEPTION", str(exc)

    def geocode_full_address(self, query: str, row_id: int = 0) -> Tuple[List[ProviderCandidate], List[ApiLog]]:
        params = {"coordType": "WGS84GEO", "fullAddr": query}
        data, status, err = self._get_json("/geo/fullAddrGeo", params)
        infos = safe_get(data or {}, "coordinateInfo", "coordinate", default=[]) or []
        if isinstance(infos, dict):
            infos = [infos]
        candidates: List[ProviderCandidate] = []
        for i, item in enumerate(infos, start=1):
            lon = item.get("lon") or item.get("newLon") or item.get("frontLon") or ""
            lat = item.get("lat") or item.get("newLat") or item.get("frontLat") or ""
            addr = item.get("fullAddress", "")
            if not addr and isinstance(item.get("newAddressList"), dict):
                new_addr = item.get("newAddressList", {}).get("newAddress", [])
                if isinstance(new_addr, dict):
                    new_addr = [new_addr]
                if new_addr:
                    addr = new_addr[0].get("fullAddressRoad", "")
            candidates.append(ProviderCandidate(
                row_id=row_id,
                original_input=query,
                candidate_no=i,
                provider="TMAP",
                candidate_type="geocoding",
                name=str(addr or query),
                address=str(addr or query),
                x=str(lon or ""),
                y=str(lat or ""),
                reason="TMAP Full Text Geocoding 후보",
            ))
        logs = [ApiLog(row_id, "TMAP 지오코딩", "TMAP", f"fullAddr={query}", status, len(candidates), candidates[0].display_address() if candidates else "", err)]
        return candidates, logs

    def search_poi(self, query: str, row_id: int = 0, count: int = 10) -> Tuple[List[ProviderCandidate], List[ApiLog]]:
        params = {"searchKeyword": query, "count": min(max(int(count), 1), 20), "resCoordType": "WGS84GEO", "reqCoordType": "WGS84GEO"}
        data, status, err = self._get_json("/pois", params)
        pois = safe_get(data or {}, "searchPoiInfo", "pois", "poi", default=[]) or []
        if isinstance(pois, dict):
            pois = [pois]
        candidates: List[ProviderCandidate] = []
        for i, item in enumerate(pois, start=1):
            name = item.get("name", "")
            upper = item.get("upperAddrName", "")
            middle = item.get("middleAddrName", "")
            lower = item.get("lowerAddrName", "")
            detail = item.get("detailAddrName", "")
            road = item.get("newAddressList", {}).get("newAddress", [{}])[0].get("fullAddressRoad", "") if isinstance(item.get("newAddressList"), dict) else ""
            addr = " ".join(x for x in [upper, middle, lower, detail] if x)
            candidates.append(ProviderCandidate(
                row_id=row_id,
                original_input=query,
                candidate_no=i,
                provider="TMAP",
                candidate_type="poi",
                name=name,
                address=addr,
                road_address=road,
                jibun_address=addr,
                x=str(item.get("noorLon", "") or item.get("frontLon", "") or ""),
                y=str(item.get("noorLat", "") or item.get("frontLat", "") or ""),
                reason="TMAP POI 후보",
            ))
        logs = [ApiLog(row_id, "TMAP POI검색", "TMAP", f"searchKeyword={query}", status, len(candidates), candidates[0].name if candidates else "", err)]
        return candidates, logs

    def reverse_coord(self, x: float, y: float, row_id: int = 0) -> Tuple[Optional[Dict[str, Any]], List[ApiLog]]:
        params = {"coordType": "WGS84GEO", "addressType": "A10", "lon": x, "lat": y}
        data, status, err = self._get_json("/geo/reversegeocoding", params)
        addr = safe_get(data or {}, "addressInfo", "fullAddress", default="")
        logs = [ApiLog(row_id, "TMAP 좌표→주소", "TMAP", f"lon={x}, lat={y}", status, 1 if addr else 0, addr, err)]
        if addr:
            return data, logs
        return None, logs

    def nearest_road(self, x: float, y: float, row_id: int = 0) -> Tuple[str, List[ApiLog]]:
        params = {"lon": x, "lat": y, "reqCoordType": "WGS84GEO", "resCoordType": "WGS84GEO"}
        data, status, err = self._get_json("/road/nearToRoad", params)
        road = safe_get(data or {}, "resultData", "header", "roadName", default="") or safe_get(data or {}, "resultData", "roadName", default="")
        logs = [ApiLog(row_id, "TMAP 가까운도로찾기", "TMAP", f"lon={x}, lat={y}", status, 1 if road else 0, road, err)]
        return str(road or ""), logs

    @staticmethod
    def route_option_code(route_option: str) -> str:
        return TMAP_ROUTE_OPTION_CODES.get(str(route_option or "").strip(), "2")

    @staticmethod
    def _pass_list(waypoints: List[Dict[str, Any]], limit: int = 5) -> str:
        pairs: List[str] = []
        for wp in waypoints[:limit]:
            try:
                x = float(wp.get("x"))
                y = float(wp.get("y"))
                pairs.append(f"{x},{y}")
            except Exception:
                continue
        return "_".join(pairs)

    @staticmethod
    def _parse_route_response(data: Dict[str, Any]) -> Dict[str, Any]:
        features = data.get("features") or []
        if isinstance(features, dict):
            features = [features]
        summary: Dict[str, Any] = {}
        geometry: List[List[float]] = []
        segments: List[Dict[str, Any]] = []

        def coerce_path(coords: Any, gtype: str) -> List[List[float]]:
            path: List[List[float]] = []
            if gtype == "LineString":
                lines = [coords]
            elif gtype == "MultiLineString":
                lines = coords or []
            else:
                lines = []
            for line in lines:
                for pair in line or []:
                    if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                        try:
                            path.append([float(pair[0]), float(pair[1])])
                        except Exception:
                            pass
            return path

        for feature in features:
            props = feature.get("properties") or {}
            if not summary:
                # 첫 feature에 전체 요약이 들어오는 경우가 많다.
                summary = {
                    "total_distance_m": props.get("totalDistance", ""),
                    "total_duration_sec": props.get("totalTime", ""),
                    "toll_cost": props.get("totalFare", props.get("tollFare", "")),
                    "taxi_fare": props.get("taxiFare", ""),
                }
            geom = feature.get("geometry") or {}
            gtype = geom.get("type") or ""
            path = coerce_path(geom.get("coordinates") or [], gtype)
            if not path:
                continue
            if geometry and path:
                geometry.extend(path[1:] if geometry[-1] == path[0] else path)
            else:
                geometry.extend(path)
            segments.append({
                "path": path,
                "traffic": props.get("traffic", props.get("trafficIndex", props.get("trafficState", ""))),
                "distance_m": props.get("distance", props.get("totalDistance", "")),
                "duration_sec": props.get("time", props.get("totalTime", "")),
                "road_name": props.get("name", props.get("roadName", "")),
                "description": props.get("description", ""),
                "turn_type": props.get("turnType", ""),
            })
        return {"summary": summary, "geometry": geometry, "segments": segments, "feature_count": len(features)}

    def route_car(
        self,
        start: Dict[str, Any],
        end: Dict[str, Any],
        waypoints: Optional[List[Dict[str, Any]]] = None,
        route_option: str = "최소시간 우선",
        row_id: int = 0,
    ) -> Tuple[Optional[Dict[str, Any]], List[ApiLog]]:
        """자동차 경로를 요청한다.

        좌표는 WGS84 경도/위도 순서로 전달한다. 기본 자동차 경로 API의 passList는
        실무 안정성을 위해 5개까지만 넣고, 초과분은 호출자 메모에서 별도 안내한다.
        """
        waypoints = list(waypoints or [])
        try:
            sx, sy = float(start.get("x")), float(start.get("y"))
            ex, ey = float(end.get("x")), float(end.get("y"))
        except Exception:
            log = ApiLog(row_id, "TMAP 자동차경로", "TMAP", "좌표검증", "INVALID_COORD", 0, "", "시점/종점 좌표가 유효하지 않습니다.")
            return None, [log]

        payload: Dict[str, Any] = {
            "startX": str(sx),
            "startY": str(sy),
            "endX": str(ex),
            "endY": str(ey),
            "reqCoordType": "WGS84GEO",
            "resCoordType": "WGS84GEO",
            "searchOption": self.route_option_code(route_option),
            "trafficInfo": "Y",
            "startName": str(start.get("name") or "시점"),
            "endName": str(end.get("name") or "종점"),
        }
        pass_list = self._pass_list(waypoints, limit=5)
        if pass_list:
            payload["passList"] = pass_list

        data, status, err = self._post_json("/routes", payload)
        parsed = self._parse_route_response(data or {}) if data else {"summary": {}, "geometry": [], "feature_count": 0}
        result_count = 1 if parsed.get("summary") or parsed.get("geometry") else 0
        memo = err
        if len(waypoints) > 5:
            memo = (memo + " | " if memo else "") + "기본 자동차 경로 API passList는 5개까지만 반영했습니다. 초과 경유지는 팀 경로 최적화 서비스에서 다중 세그먼트로 처리하세요."
        log = ApiLog(
            row_id,
            "TMAP 자동차경로",
            "TMAP",
            f"{start.get('name','시점')} -> {end.get('name','종점')} / 경유지 {min(len(waypoints),5)}건 / 옵션 {route_option}({payload['searchOption']})",
            status,
            result_count,
            f"거리={parsed.get('summary',{}).get('total_distance_m','')}, 시간={parsed.get('summary',{}).get('total_duration_sec','')}",
            memo,
        )
        if not result_count:
            return None, [log]
        return {"raw": data, **parsed, "option_code": payload["searchOption"], "used_waypoint_count": min(len(waypoints), 5)}, [log]

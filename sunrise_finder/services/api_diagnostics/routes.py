# -*- coding: utf-8 -*-
"""도로 경로와 TMAP API 진단."""
from __future__ import annotations

import time

from ...integrations.api_registry import API_ENDPOINTS
from ...security.sanitizer import redact_text
from .common import ApiCommunicationResult


class RouteDiagnosticsMixin:
    KAKAO_ROUTE_URL = API_ENDPOINTS["kakao_mobility_route"].url
    TMAP_POI_URL = API_ENDPOINTS["tmap_poi"].url
    TMAP_ROUTE_URL = API_ENDPOINTS["tmap_route"].url

    def check_kakao_route(self) -> ApiCommunicationResult:
        key = self.keys.get("KAKAO_REST_API_KEY", "")
        if not key:
            return self._missing_key("카카오모빌리티", "자동차 경로", "KAKAO_REST_API_KEY")
        start = time.perf_counter()
        try:
            resp = self._request(
                "GET", self.KAKAO_ROUTE_URL,
                params={
                    "origin": "126.9784,37.5666,name=서울시청",
                    "destination": "126.9769,37.5716,name=광화문",
                    "priority": "TIME", "alternatives": "false", "road_details": "true",
                },
                headers={"Authorization": f"KakaoAK {key}"},
            )
            data = self._json_or_none(resp) or {}
            routes = data.get("routes", []) if isinstance(data, dict) else []
            if isinstance(routes, dict):
                routes = [routes]
            routes = [item for item in routes if isinstance(item, dict)] if isinstance(routes, list) else []
            ok = resp.status_code == 200 and bool(routes)
            message = str(data.get("message", "") or data.get("msg", "") or self._response_excerpt(resp))
            if ok:
                summary = routes[0].get("summary", {}) if isinstance(routes[0], dict) else {}
                distance = int(summary.get("distance", 0) or 0) if isinstance(summary, dict) else 0
                duration = int(summary.get("duration", 0) or 0) if isinstance(summary, dict) else 0
                detail = f"거리 {distance:,}m · 예상 {duration // 60}분 {duration % 60}초"
            else:
                detail = message
            status = "PASS" if ok else self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(message, "NO_DATA")
            return ApiCommunicationResult(
                "카카오모빌리티", "자동차 경로", ok, status, resp.status_code,
                self._elapsed_ms(start), len(routes), redact_text(detail),
            )
        except Exception as exc:
            return self._network_error("카카오모빌리티", "자동차 경로", start, exc)

    def check_tmap_poi(self, poi: str) -> ApiCommunicationResult:
        key = self.keys.get("TMAP_APP_KEY", "")
        if not key:
            return self._missing_key("TMAP", "POI 검색", "TMAP_APP_KEY")
        start = time.perf_counter()
        try:
            resp = self._request(
                "GET", self.TMAP_POI_URL,
                params={
                    "version": "1", "format": "json", "searchKeyword": poi, "count": 5,
                    "resCoordType": "WGS84GEO", "reqCoordType": "WGS84GEO",
                },
                headers={"appKey": key},
            )
            data = self._json_or_none(resp) or {}
            pois = (((data.get("searchPoiInfo", {}) or {}).get("pois", {}) or {}).get("poi", [])) if isinstance(data, dict) else []
            if isinstance(pois, dict):
                pois = [pois]
            rows = [item for item in pois if isinstance(item, dict)] if isinstance(pois, list) else []
            ok = resp.status_code == 200 and bool(rows)
            message = str(data.get("error", {}) or data.get("message", "") or self._response_excerpt(resp))
            detail = str(rows[0].get("name") or rows[0].get("upperAddrName") or "POI 후보 응답 확인") if ok else message
            status = "PASS" if ok else self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(message, "NO_DATA")
            return ApiCommunicationResult(
                "TMAP", "POI 검색", ok, status, resp.status_code,
                self._elapsed_ms(start), len(rows), redact_text(detail),
            )
        except Exception as exc:
            return self._network_error("TMAP", "POI 검색", start, exc)

    def check_tmap_route(self) -> ApiCommunicationResult:
        key = self.keys.get("TMAP_APP_KEY", "")
        if not key:
            return self._missing_key("TMAP", "자동차 경로", "TMAP_APP_KEY")
        start = time.perf_counter()
        payload = {
            "startX": "126.9784", "startY": "37.5666",
            "endX": "126.9769", "endY": "37.5716",
            "reqCoordType": "WGS84GEO", "resCoordType": "WGS84GEO",
            "searchOption": "2", "trafficInfo": "Y",
            "startName": "서울시청", "endName": "광화문",
        }
        try:
            resp = self._request(
                "POST", self.TMAP_ROUTE_URL,
                params={"version": "1", "format": "json"}, json=payload,
                headers={"appKey": key, "Content-Type": "application/json"},
            )
            data = self._json_or_none(resp) or {}
            features = data.get("features", []) if isinstance(data, dict) else []
            if isinstance(features, dict):
                features = [features]
            rows = [item for item in features if isinstance(item, dict)] if isinstance(features, list) else []
            ok = resp.status_code == 200 and bool(rows)
            message = str(data.get("error", {}) or data.get("message", "") or self._response_excerpt(resp))
            if ok:
                summary = next((item.get("properties", {}) for item in rows if isinstance(item.get("properties"), dict) and item.get("properties", {}).get("totalDistance") is not None), {})
                distance = int(summary.get("totalDistance", 0) or 0)
                duration = int(summary.get("totalTime", 0) or 0)
                detail = f"거리 {distance:,}m · 예상 {duration // 60}분 {duration % 60}초"
            else:
                detail = message
            status = "PASS" if ok else self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(message, "NO_DATA")
            return ApiCommunicationResult(
                "TMAP", "자동차 경로", ok, status, resp.status_code,
                self._elapsed_ms(start), len(rows), redact_text(detail),
            )
        except Exception as exc:
            return self._network_error("TMAP", "자동차 경로", start, exc)


__all__ = ["RouteDiagnosticsMixin"]

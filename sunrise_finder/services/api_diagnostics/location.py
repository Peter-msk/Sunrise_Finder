# -*- coding: utf-8 -*-
"""주소·지도·장소검색 API 진단."""
from __future__ import annotations

import time
from typing import Any

from ...integrations.api_registry import API_ENDPOINTS
from ...security.sanitizer import redact_text
from .common import ApiCommunicationResult


class LocationDiagnosticsMixin:
    VWORLD_URL = API_ENDPOINTS["vworld_address"].url
    JUSO_URL = API_ENDPOINTS["juso_search"].url
    VWORLD_WMTS_URL = API_ENDPOINTS["vworld_wmts"].url
    VWORLD_WMS_URL = API_ENDPOINTS["vworld_wms"].url
    VWORLD_WFS_URL = API_ENDPOINTS["vworld_wfs"].url
    KAKAO_REST_URL = API_ENDPOINTS["kakao_local_keyword"].url
    KAKAO_JS_URL = API_ENDPOINTS["kakao_maps_js"].url

    def check_vworld(self, address: str) -> ApiCommunicationResult:
        key = self.keys.get("VWORLD_API_KEY", "")
        if not key:
            return self._missing_key("VWorld", "주소→좌표", "VWORLD_API_KEY")
        start = time.perf_counter()
        try:
            resp = self._request("GET", self.VWORLD_URL, params={
                "service": "address", "request": "getcoord", "version": "2.0",
                "crs": "EPSG:4326", "address": address, "refine": "true",
                "simple": "false", "format": "json", "errorformat": "json",
                "type": "road", "key": key,
            })
            data = self._json_or_none(resp) or {}
            response = data.get("response", {}) if isinstance(data, dict) else {}
            api_status = str((response or {}).get("status", "") or "")
            result = (response or {}).get("result", {}) or {}
            point = result.get("point", {}) if isinstance(result, dict) else {}
            x, y = str(point.get("x", "") or ""), str(point.get("y", "") or "")
            ok = resp.status_code == 200 and bool(x and y)
            error = str((response or {}).get("error", {}).get("text", "") or api_status or self._response_excerpt(resp))
            detail = f"좌표 {x}, {y}" if ok else error
            status = "PASS" if ok else self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(error, "NO_DATA")
            return ApiCommunicationResult(
                "VWorld", "주소→좌표", ok, status, resp.status_code,
                self._elapsed_ms(start), 1 if ok else 0, redact_text(detail),
            )
        except Exception as exc:
            return self._network_error("VWorld", "주소→좌표", start, exc)

    def check_vworld_wmts(self) -> ApiCommunicationResult:
        key = self.keys.get("VWORLD_API_KEY", "")
        if not key:
            return self._missing_key("VWorld Map", "WMTS 일반지도", "VWORLD_API_KEY")
        start = time.perf_counter()
        try:
            url = f"{self.VWORLD_WMTS_URL}/{key}/Base/7/49/108.png"
            resp = self._request("GET", url)
            content_type = str(resp.headers.get("Content-Type", ""))
            ok = resp.status_code == 200 and content_type.lower().startswith("image/") and len(resp.content or b"") > 100
            detail = "일반지도 타일 응답 확인" if ok else (self._response_excerpt(resp) or f"content_type={content_type}")
            status = "PASS" if ok else self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(detail, "INVALID_RESPONSE")
            return ApiCommunicationResult(
                "VWorld Map", "WMTS 일반지도", ok, status, resp.status_code,
                self._elapsed_ms(start), 1 if ok else 0, detail,
            )
        except Exception as exc:
            return self._network_error("VWorld Map", "WMTS 일반지도", start, exc)

    def check_vworld_wms(self) -> ApiCommunicationResult:
        key = self.keys.get("VWORLD_API_KEY", "")
        if not key:
            return self._missing_key("VWorld Map", "WMS 보호지구", "VWORLD_API_KEY")
        start = time.perf_counter()
        try:
            params: dict[str, Any] = {
                "service": "WMS", "request": "GetMap", "version": "1.3.0",
                "apikey": key, "layers": "lt_c_uq126", "styles": "lt_c_uq126",
                "crs": "EPSG:900913", "bbox": "14126490,4501967,14148754,4530141",
                "width": 256, "height": 256, "format": "image/png", "transparent": "true",
                "exceptions": "text/xml", "title": "보호지구",
            }
            domain = str(self.keys.get("VWORLD_API_DOMAIN", "") or "").strip()
            if domain:
                params["DOMAIN"] = domain
            resp = self._request("GET", self.VWORLD_WMS_URL, params=params)
            content_type = str(resp.headers.get("Content-Type", ""))
            ok = resp.status_code == 200 and content_type.lower().startswith("image/") and len(resp.content or b"") > 100
            detail = "보호지구 WMS 이미지 응답 확인" if ok else (self._response_excerpt(resp) or f"content_type={content_type}")
            status = "PASS" if ok else self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(detail, "INVALID_RESPONSE")
            return ApiCommunicationResult(
                "VWorld Map", "WMS 보호지구", ok, status, resp.status_code,
                self._elapsed_ms(start), 1 if ok else 0, detail,
            )
        except Exception as exc:
            return self._network_error("VWorld Map", "WMS 보호지구", start, exc)

    def check_vworld_wfs(self) -> ApiCommunicationResult:
        key = self.keys.get("VWORLD_API_KEY", "")
        if not key:
            return self._missing_key("VWorld Spatial", "WFS 보호지구", "VWORLD_API_KEY")
        start = time.perf_counter()
        try:
            params: dict[str, Any] = {
                "service": "WFS", "request": "GetFeature", "version": "1.1.0",
                "key": key, "typename": "lt_c_uq126", "bbox": "37.45,126.90,37.65,127.10",
                "srsname": "EPSG:4326", "output": "application/json", "exceptions": "text/xml",
                "maxfeatures": 10,
            }
            domain = str(self.keys.get("VWORLD_API_DOMAIN", "") or "").strip()
            if domain:
                params["domain"] = domain
            resp = self._request("GET", self.VWORLD_WFS_URL, params=params)
            data = self._json_or_none(resp)
            features: list[Any] = []
            api_status = ""
            api_message = ""
            if isinstance(data, dict):
                if data.get("type") == "FeatureCollection":
                    features = list(data.get("features") or [])
                response = data.get("response")
                if isinstance(response, dict):
                    api_status = str(response.get("status", "") or "")
                    error = response.get("error", {})
                    if isinstance(error, dict):
                        api_message = str(error.get("text", "") or error.get("message", "") or "")
                    result = response.get("result")
                    if isinstance(result, dict):
                        collection = result.get("featureCollection") or result
                        if isinstance(collection, dict):
                            features = list(collection.get("features") or features)
            service_ok = not api_status or api_status.upper() in {"OK", "SUCCESS"}
            ok = resp.status_code == 200 and isinstance(data, dict) and service_ok
            if not ok:
                detail = api_message or api_status or self._response_excerpt(resp)
                status = self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(detail, "API_ERROR")
            else:
                first_name = ""
                if features and isinstance(features[0], dict):
                    props = features[0].get("properties", {})
                    if isinstance(props, dict):
                        first_name = str(props.get("name") or props.get("unq_nm") or props.get("fac_name") or "")
                detail = f"GeoJSON {len(features)}건" + (f" · 예시 {first_name}" if first_name else "")
                status = "PASS" if features else "PASS_EMPTY"
            return ApiCommunicationResult(
                "VWorld Spatial", "WFS 보호지구", ok, status, resp.status_code,
                self._elapsed_ms(start), len(features), redact_text(detail),
            )
        except Exception as exc:
            return self._network_error("VWorld Spatial", "WFS 보호지구", start, exc)

    def _juso_request(self, address: str) -> tuple[ApiCommunicationResult, list[dict[str, Any]]]:
        key = self.keys.get("JUSO_API_KEY", "")
        if not key:
            return self._missing_key("JUSO", "도로명주소 검색", "JUSO_API_KEY"), []
        start = time.perf_counter()
        try:
            resp = self._request("GET", self.JUSO_URL, params={
                "confmKey": key, "currentPage": 1, "countPerPage": 10,
                "keyword": address, "resultType": "json", "hstryYn": "N", "firstSort": "none",
            })
            data = self._json_or_none(resp) or {}
            results = data.get("results", {}) if isinstance(data, dict) else {}
            common = results.get("common", {}) if isinstance(results, dict) else {}
            rows = results.get("juso", []) if isinstance(results, dict) else []
            if isinstance(rows, dict):
                rows = [rows]
            rows = [item for item in rows if isinstance(item, dict)] if isinstance(rows, list) else []
            error_code = str(common.get("errorCode", "") or "")
            error_message = str(common.get("errorMessage", "") or "")
            api_ok = error_code in {"0", "00", ""}
            ok = resp.status_code == 200 and api_ok and bool(rows)
            if resp.status_code != 200:
                status = self._http_category(resp.status_code)
            elif not api_ok:
                status = self._message_category(error_message + " " + error_code)
            elif not rows:
                status = "NO_DATA"
            else:
                status = "PASS"
            if ok:
                first = rows[0]
                detail = str(first.get("roadAddr") or first.get("jibunAddr") or "주소 후보 응답 확인")
            else:
                detail = error_message or self._response_excerpt(resp)
            return ApiCommunicationResult(
                "JUSO", "도로명주소 검색", ok, status, resp.status_code,
                self._elapsed_ms(start), len(rows), redact_text(detail),
            ), rows
        except Exception as exc:
            return self._network_error("JUSO", "도로명주소 검색", start, exc), []

    def check_juso(self, address: str) -> ApiCommunicationResult:
        result, _ = self._juso_request(address)
        return result

    def check_kakao_rest(self, poi: str) -> ApiCommunicationResult:
        key = self.keys.get("KAKAO_REST_API_KEY", "")
        if not key:
            return self._missing_key("Kakao REST", "키워드 장소검색", "KAKAO_REST_API_KEY")
        start = time.perf_counter()
        try:
            resp = self._request(
                "GET", self.KAKAO_REST_URL, params={"query": poi, "size": 5},
                headers={"Authorization": f"KakaoAK {key}"},
            )
            data = self._json_or_none(resp) or {}
            rows = data.get("documents", []) if isinstance(data, dict) else []
            if isinstance(rows, dict):
                rows = [rows]
            rows = [item for item in rows if isinstance(item, dict)] if isinstance(rows, list) else []
            ok = resp.status_code == 200 and bool(rows)
            message = str(data.get("message", "") or data.get("msg", "") or self._response_excerpt(resp))
            if ok:
                first = rows[0]
                detail = str(first.get("place_name") or first.get("address_name") or "장소 후보 응답 확인")
            else:
                detail = message
            status = "PASS" if ok else self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(message, "NO_DATA")
            return ApiCommunicationResult(
                "Kakao REST", "키워드 장소검색", ok, status, resp.status_code,
                self._elapsed_ms(start), len(rows), redact_text(detail),
            )
        except Exception as exc:
            return self._network_error("Kakao REST", "키워드 장소검색", start, exc)

    def check_kakao_js(self) -> ApiCommunicationResult:
        key = self.keys.get("KAKAO_JS_KEY", "")
        if not key:
            return self._missing_key("Kakao JavaScript", "지도 SDK 로드", "KAKAO_JS_KEY")
        start = time.perf_counter()
        try:
            resp = self._request(
                "GET", self.KAKAO_JS_URL,
                params={"appkey": key, "autoload": "false"},
                headers={"Referer": "http://localhost:17810/map.html"},
            )
            body = (resp.text or "")[:5000]
            ok = resp.status_code == 200 and ("kakao" in body.lower() or "maps" in body.lower())
            detail = (
                "SDK 응답 확인 · localhost:17810 등록은 실제 지도 화면에서 최종 확인"
                if ok else (body[:300] or f"HTTP {resp.status_code}")
            )
            status = "PASS" if ok else self._http_category(resp.status_code) if resp.status_code != 200 else self._message_category(detail, "INVALID_RESPONSE")
            return ApiCommunicationResult(
                "Kakao JavaScript", "지도 SDK 로드", ok, status, resp.status_code,
                self._elapsed_ms(start), 1 if ok else 0, redact_text(detail),
            )
        except Exception as exc:
            return self._network_error("Kakao JavaScript", "지도 SDK 로드", start, exc)


__all__ = ["LocationDiagnosticsMixin"]

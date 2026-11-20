# -*- coding: utf-8 -*-
"""VWorld API 클라이언트."""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

from ..constants import DEFAULT_DELAY_SECONDS, HTTP_MAX_RETRIES, REQUEST_TIMEOUT, VWORLD_COORD_EPSG
from ..models import ApiLog
from ..utils.text import safe_get
from .http_util import request_with_retry, timeout_for_provider

class VWorldClient:
    def __init__(
        self, api_key: str, delay_seconds: float = DEFAULT_DELAY_SECONDS,
        request_timeout: int = REQUEST_TIMEOUT, max_retries: int = HTTP_MAX_RETRIES,
    ):
        self.api_key = api_key
        self.delay_seconds = delay_seconds
        self.request_timeout = timeout_for_provider("VWORLD", request_timeout)
        self.max_retries = max(0, int(max_retries))
        self.base_url = "https://api.vworld.kr/req/address"

    def _get_json(self, params: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str, str]:
        if requests is None:
            return None, "ERROR", "requests 패키지가 없습니다."
        if not self.api_key:
            return None, "NO_KEY", "VWorld API 키가 없습니다."
        params = dict(params)
        params["key"] = self.api_key
        try:
            time.sleep(self.delay_seconds)
            resp = request_with_retry(
                "GET", self.base_url, params=params,
                timeout=self.request_timeout, max_retries=self.max_retries,
                provider="VWORLD", operation=str(params.get("request") or "address") + ":" + str(params.get("type") or ""),
            )
            status = f"HTTP {resp.status_code}"
            if resp.status_code != 200:
                return None, status, resp.text[:500]
            return resp.json(), status, ""
        except Exception as exc:
            return None, "EXCEPTION", str(exc)

    def search_address(self, address: str, row_id: int = 0) -> Tuple[Optional[Dict[str, Any]], List[ApiLog]]:
        logs: List[ApiLog] = []
        if not self.api_key:
            logs.append(ApiLog(row_id, "VWorld 현행주소 검색", "VWorld", address, "NO_KEY", 0, "", "VWorld API 키 없음"))
            return None, logs

        # 입력 형태에 맞는 주소유형을 먼저 조회해 불필요한 2차 호출을 줄인다.
        road_like = bool(re.search(r"(?:대로|로|길)\s*\d", str(address or "")))
        type_order = ("road", "parcel") if road_like else ("parcel", "road")
        for addr_type in type_order:
            params = {
                "service": "address",
                "request": "getcoord",
                "version": "2.0",
                "crs": VWORLD_COORD_EPSG,
                "address": address,
                "refine": "true",
                "simple": "false",
                "format": "json",
                "type": addr_type,
            }
            data, status, err = self._get_json(params)
            result_status = safe_get(data or {}, "response", "status", default="")
            result = safe_get(data or {}, "response", "result", default={}) or {}
            point = result.get("point") if isinstance(result, dict) else None
            count = 1 if point else 0
            logs.append(ApiLog(
                row_id=row_id,
                step=f"VWorld 현행주소 검색({addr_type})",
                api_name="VWorld",
                request_summary=f"address={address}, type={addr_type}",
                response_status=f"{status}, {result_status}".strip(", "),
                result_count=count,
                selected_candidate=str(result.get("text", "")) if isinstance(result, dict) else "",
                memo=err,
            ))
            if point:
                return result, logs
        return None, logs

    def reverse_coord(self, x: float, y: float, row_id: int = 0) -> Tuple[Optional[Dict[str, Any]], List[ApiLog]]:
        logs: List[ApiLog] = []
        if not self.api_key:
            logs.append(ApiLog(row_id, "VWorld 좌표→주소", "VWorld", f"{x},{y}", "NO_KEY", 0, "", "VWorld API 키 없음"))
            return None, logs
        params = {
            "service": "address",
            "request": "getAddress",
            "version": "2.0",
            "crs": VWORLD_COORD_EPSG,
            "point": f"{x},{y}",
            "format": "json",
            "type": "both",
        }
        data, status, err = self._get_json(params)
        result_status = safe_get(data or {}, "response", "status", default="")
        results = safe_get(data or {}, "response", "result", default=[]) or []
        if isinstance(results, dict):
            results = [results]
        logs.append(ApiLog(
            row_id=row_id,
            step="VWorld 좌표→주소",
            api_name="VWorld",
            request_summary=f"point={x},{y}",
            response_status=f"{status}, {result_status}".strip(", "),
            result_count=len(results),
            selected_candidate="",
            memo=err,
        ))
        if results:
            return {"results": results}, logs
        return None, logs


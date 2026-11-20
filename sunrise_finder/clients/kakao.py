# -*- coding: utf-8 -*-
"""Kakao Local API 클라이언트.

선택형 보조 엔진이다. 키가 없거나 오류가 나면 기존 VWorld/JUSO 흐름을 방해하지 않고 로그만 남긴다.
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

class KakaoLocalClient:
    def __init__(
        self,
        rest_api_key: str,
        delay_seconds: float = DEFAULT_DELAY_SECONDS,
        request_timeout: int = REQUEST_TIMEOUT,
        max_retries: int = HTTP_MAX_RETRIES,
    ):
        self.api_key = rest_api_key
        self.delay_seconds = delay_seconds
        self.request_timeout = timeout_for_provider("KAKAO", request_timeout)
        self.max_retries = max(0, int(max_retries))
        self.base_url = "https://dapi.kakao.com"

    def _get_json(self, path: str, params: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str, str]:
        if requests is None:
            return None, "ERROR", "requests 패키지가 없습니다."
        if not self.api_key:
            return None, "NO_KEY", "Kakao REST API 키가 없습니다."
        headers = {"Authorization": f"KakaoAK {self.api_key}"}
        try:
            time.sleep(self.delay_seconds)
            resp = request_with_retry(
                "GET", self.base_url + path, params=params, headers=headers,
                timeout=self.request_timeout, max_retries=self.max_retries,
                provider="KAKAO", operation=path,
            )
            status = f"HTTP {resp.status_code}"
            if resp.status_code != 200:
                return None, status, resp.text[:500]
            return resp.json(), status, ""
        except Exception as exc:
            return None, "EXCEPTION", str(exc)

    def search_address(self, query: str, row_id: int = 0, size: int = 10) -> Tuple[List[ProviderCandidate], List[ApiLog]]:
        params = {"query": query, "size": min(max(int(size), 1), 30)}
        data, status, err = self._get_json("/v2/local/search/address.json", params)
        docs = safe_get(data or {}, "documents", default=[]) or []
        if isinstance(docs, dict):
            docs = [docs]
        candidates: List[ProviderCandidate] = []
        for i, item in enumerate(docs, start=1):
            address = item.get("address", {}) or {}
            road = item.get("road_address", {}) or {}
            x = item.get("x") or address.get("x") or road.get("x") or ""
            y = item.get("y") or address.get("y") or road.get("y") or ""
            addr_name = item.get("address_name", "") or address.get("address_name", "") or road.get("address_name", "")
            road_name = road.get("address_name", "") if isinstance(road, dict) else ""
            jibun_name = address.get("address_name", "") if isinstance(address, dict) else ""
            candidates.append(ProviderCandidate(
                row_id=row_id,
                original_input=query,
                candidate_no=i,
                provider="Kakao",
                candidate_type="address",
                name=addr_name,
                address=addr_name,
                road_address=road_name,
                jibun_address=jibun_name,
                x=str(x or ""),
                y=str(y or ""),
                legal_dong_code=str(address.get("b_code", "") if isinstance(address, dict) else ""),
                reason="Kakao 주소검색 후보",
            ))
        logs = [ApiLog(row_id, "Kakao 주소검색", "Kakao", f"query={query}", status, len(candidates), candidates[0].display_address() if candidates else "", err)]
        return candidates, logs

    def search_keyword(self, query: str, row_id: int = 0, size: int = 10) -> Tuple[List[ProviderCandidate], List[ApiLog]]:
        params = {"query": query, "size": min(max(int(size), 1), 15)}
        data, status, err = self._get_json("/v2/local/search/keyword.json", params)
        docs = safe_get(data or {}, "documents", default=[]) or []
        if isinstance(docs, dict):
            docs = [docs]
        candidates: List[ProviderCandidate] = []
        for i, item in enumerate(docs, start=1):
            candidates.append(ProviderCandidate(
                row_id=row_id,
                original_input=query,
                candidate_no=i,
                provider="Kakao",
                candidate_type="keyword",
                name=item.get("place_name", ""),
                address=item.get("address_name", ""),
                road_address=item.get("road_address_name", ""),
                jibun_address=item.get("address_name", ""),
                x=str(item.get("x", "") or ""),
                y=str(item.get("y", "") or ""),
                reason="Kakao 키워드/장소 후보",
            ))
        logs = [ApiLog(row_id, "Kakao 키워드검색", "Kakao", f"query={query}", status, len(candidates), candidates[0].name if candidates else "", err)]
        return candidates, logs

    def reverse_coord(self, x: float, y: float, row_id: int = 0) -> Tuple[Optional[Dict[str, Any]], List[ApiLog]]:
        params = {"x": x, "y": y, "input_coord": "WGS84"}
        data, status, err = self._get_json("/v2/local/geo/coord2address.json", params)
        docs = safe_get(data or {}, "documents", default=[]) or []
        logs = [ApiLog(row_id, "Kakao 좌표→주소", "Kakao", f"x={x}, y={y}", status, len(docs) if isinstance(docs, list) else 0, "", err)]
        if docs:
            return {"documents": docs}, logs
        return None, logs

# -*- coding: utf-8 -*-
"""공공데이터포털 법정동코드 보조 클라이언트."""
from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Tuple

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

from ..constants import DEFAULT_DELAY_SECONDS, REQUEST_TIMEOUT
from ..models import ApiLog
from ..utils.text import normalize_address_text, safe_get
from .http_util import request_with_retry, timeout_for_provider

class PublicDataLegalDongClient:
    """행정표준코드 법정동코드 조회용 선택형 클라이언트.

    공공데이터포털 API별 응답 포맷이 JSON/XML로 다를 수 있어 lenient parser로 처리한다.
    기본 URL은 행정안전부 행정표준코드 법정동코드 계열에서 널리 쓰이는 형태를 사용한다.
    실제 운영 전에는 data.go.kr 활용신청 후 미리보기 요청으로 URL/파라미터를 확인해야 한다.
    """

    def __init__(self, api_key: str, delay_seconds: float = DEFAULT_DELAY_SECONDS):
        self.api_key = api_key
        self.delay_seconds = delay_seconds
        self.base_url = "https://apis.data.go.kr/1741000/StanReginCd/getStanReginCdList"

    def _get(self, params: Dict[str, Any]) -> Tuple[Any, str, str]:
        if requests is None:
            return None, "ERROR", "requests 패키지가 없습니다."
        if not self.api_key:
            return None, "NO_KEY", "공공데이터포털 API 키가 없습니다."
        params = dict(params)
        params["serviceKey"] = self.api_key
        try:
            time.sleep(self.delay_seconds)
            resp = request_with_retry(
                "GET", self.base_url, params=params,
                timeout=timeout_for_provider("PUBLIC_DATA", REQUEST_TIMEOUT),
                provider="PUBLIC_DATA", operation="legal_region_code",
            )
            status = f"HTTP {resp.status_code}"
            if resp.status_code != 200:
                return None, status, resp.text[:500]
            text = resp.text.strip()
            if text.startswith("{") or text.startswith("["):
                return resp.json(), status, ""
            return text, status, ""
        except Exception as exc:
            return None, "EXCEPTION", str(exc)

    def search_legal_dong(self, keyword: str, row_id: int = 0, num_rows: int = 20) -> Tuple[List[Dict[str, str]], List[ApiLog]]:
        keyword = normalize_address_text(keyword)
        params = {"pageNo": 1, "numOfRows": min(max(int(num_rows), 1), 100), "type": "json", "locatadd_nm": keyword}
        data, status, err = self._get(params)
        rows = self._parse_rows(data)
        logs = [ApiLog(row_id, "공공데이터 법정동코드 조회", "PUBLIC_DATA", f"locatadd_nm={keyword}", status, len(rows), rows[0].get("locatadd_nm", "") if rows else "", err)]
        return rows, logs

    def validate_address(self, address: str, row_id: int = 0) -> Tuple[str, str, str, List[ApiLog]]:
        """주소 문자열의 법정동 존재 여부를 검증한다.

        반환: 검증결과, 법정동코드, 유효여부, 로그
        """
        if not self.api_key:
            return "공공데이터 API 키 없음", "", "미확인", [ApiLog(row_id, "공공데이터 법정동 검증", "PUBLIC_DATA", address, "NO_KEY", 0, "", "키 없음으로 건너뜀")]
        rows, logs = self.search_legal_dong(address, row_id=row_id, num_rows=10)
        if not rows:
            return "법정동코드 후보 없음", "", "미확인", logs
        current = [r for r in rows if str(r.get("locathigh_cd", "")) != "" or str(r.get("locallow_nm", "")) != ""]
        best = rows[0]
        code = best.get("region_cd") or best.get("regionCd") or best.get("locatadd_cd") or best.get("법정동코드") or ""
        name = best.get("locatadd_nm") or best.get("법정동명") or ""
        result = f"법정동 후보 {len(rows)}건; 대표={name}"
        validity = "유효후보있음" if current else "후보있음"
        return result, str(code), validity, logs

    def _parse_rows(self, data: Any) -> List[Dict[str, str]]:
        if not data:
            return []
        if isinstance(data, dict):
            # 공공데이터포털 자동변환 API와 행정표준코드 API의 흔한 구조를 모두 허용한다.
            candidates = [
                safe_get(data, "StanReginCd", "row", default=None),
                safe_get(data, "response", "body", "items", "item", default=None),
                safe_get(data, "body", "items", "item", default=None),
                safe_get(data, "items", "item", default=None),
                data.get("data"),
            ]
            for item in candidates:
                if item:
                    if isinstance(item, dict):
                        return [{str(k): str(v or "") for k, v in item.items()}]
                    if isinstance(item, list):
                        return [{str(k): str(v or "") for k, v in x.items()} for x in item if isinstance(x, dict)]
            return []
        if isinstance(data, str):
            try:
                root = ET.fromstring(data.encode("utf-8"))
            except Exception:
                return []
            rows = []
            for node_name in ("row", "item"):
                for node in root.findall(f".//{node_name}"):
                    rows.append({child.tag: child.text or "" for child in list(node)})
            return rows
        return []

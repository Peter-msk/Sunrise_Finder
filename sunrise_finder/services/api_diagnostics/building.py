# -*- coding: utf-8 -*-
"""건축HUB 승인·실제주소 연계 진단."""
from __future__ import annotations

import time
from typing import Any, Iterable, Mapping, Optional
from urllib.parse import unquote

from ...integrations.api_registry import BUILDING_HUB_OPERATIONS, building_hub_endpoint
from ...security.sanitizer import redact_text
from .common import ApiCommunicationResult


class BuildingDiagnosticsMixin:
    DEFAULT_BUILDING_QUERY = {
        "sigunguCd": "11680", "bjdongCd": "10100", "platGbCd": "0",
        "bun": "0737", "ji": "0000",
    }

    @staticmethod
    def _building_query_from_juso(rows: Iterable[dict[str, Any]]) -> Optional[dict[str, str]]:
        for item in rows:
            adm = str(item.get("admCd", "") or "").strip()
            bun = str(item.get("lnbrMnnm", "") or "").strip()
            ji = str(item.get("lnbrSlno", "") or "0").strip() or "0"
            if len(adm) < 10 or not bun:
                continue
            mt_yn = str(item.get("mtYn", "") or "").strip().upper()
            jibun_addr = str(item.get("jibunAddr", "") or "")
            plat = "1" if mt_yn == "1" or " 산 " in f" {jibun_addr} " else "0"
            return {
                "sigunguCd": adm[:5], "bjdongCd": adm[5:10], "platGbCd": plat,
                "bun": bun.zfill(4), "ji": ji.zfill(4),
            }
        return None

    def _check_building_hub_query(
        self, query: Mapping[str, str], operation: str, operation_key: str = "title"
    ) -> ApiCommunicationResult:
        key = self.keys.get("PUBLIC_DATA_API_KEY", "")
        if not key:
            return self._missing_key("건축HUB", operation, "PUBLIC_DATA_API_KEY")
        start = time.perf_counter()
        # data.go.kr은 디코딩 키와 이미 인코딩된 키를 모두 제공한다. requests가 `%`를
        # 다시 인코딩하지 않도록 실제 클라이언트와 동일하게 한 번 디코딩한다.
        normalized_key = unquote(key) if "%" in key else key
        params: dict[str, Any] = {
            "serviceKey": normalized_key, **dict(query), "numOfRows": 10, "pageNo": 1, "_type": "json",
        }
        try:
            resp = self._request("GET", building_hub_endpoint(operation_key), params=params)
            data = self._json_or_none(resp)
            rows_out: list[dict[str, Any]] = []
            result_code = ""
            result_msg = ""
            total_count = 0
            if isinstance(data, dict):
                response = data.get("response", data)
                header = response.get("header", {}) if isinstance(response, dict) else {}
                body = response.get("body", {}) if isinstance(response, dict) else {}
                result_code = str(header.get("resultCode", data.get("resultCode", "")) or "")
                result_msg = str(header.get("resultMsg", data.get("resultMsg", data.get("message", ""))) or "")
                if isinstance(body, dict):
                    items = body.get("items", body.get("item", []))
                    if isinstance(items, dict) and "item" in items:
                        items = items.get("item")
                    if isinstance(items, dict):
                        rows_out = [items]
                    elif isinstance(items, list):
                        rows_out = [item for item in items if isinstance(item, dict)]
                    try:
                        total_count = int(str(body.get("totalCount", len(rows_out)) or 0).replace(",", ""))
                    except Exception:
                        total_count = len(rows_out)
            if data is None:
                import xml.etree.ElementTree as ET
                try:
                    root = ET.fromstring((resp.text or "").encode("utf-8"))
                    result_code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or ""
                    result_msg = root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg") or root.findtext(".//errMsg") or ""
                    rows_out = [{child.tag: child.text or "" for child in list(node)} for node in root.findall(".//item")]
                    total_count = len(rows_out)
                except Exception:
                    result_msg = self._response_excerpt(resp)

            success_codes = {"", "0", "00", "0000", "NORMAL_CODE", "INFO-000"}
            auth_ok = resp.status_code == 200 and result_code in success_codes
            if resp.status_code != 200:
                status = self._http_category(resp.status_code)
            elif result_code not in success_codes:
                status = self._message_category(result_msg + " " + result_code)
            elif rows_out:
                status = "PASS"
            else:
                status = "PASS_NO_DATA"
            if auth_ok and rows_out:
                first = rows_out[0]
                example = str(first.get("bldNm") or first.get("platPlc") or first.get("mainPurpsCdNm") or "")
                detail = f"{operation} {len(rows_out)}건" + (f" · 예시 {example}" if example else "")
            elif auth_ok:
                detail = f"인증·활용승인 정상 · 샘플 지번 결과 0건(total={total_count})"
            else:
                detail = result_msg or f"resultCode={result_code}"
            return ApiCommunicationResult(
                "건축HUB", operation, auth_ok, status, resp.status_code,
                self._elapsed_ms(start), len(rows_out), redact_text(detail),
            )
        except Exception as exc:
            return self._network_error("건축HUB", operation, start, exc)

    def check_building_hub_operation(
        self, operation_key: str, query: Optional[Mapping[str, str]] = None
    ) -> ApiCommunicationResult:
        spec = next((item for item in BUILDING_HUB_OPERATIONS if item.key == operation_key), None)
        if spec is None:
            return ApiCommunicationResult(
                "건축HUB", str(operation_key), False, "UNSUPPORTED_OPERATION",
                detail="등록되지 않은 상세기능입니다.",
            )
        return self._check_building_hub_query(
            query or self.DEFAULT_BUILDING_QUERY, f"{spec.label} 단독진단", operation_key
        )

    def check_building_hub_direct(self, query: Optional[Mapping[str, str]] = None) -> ApiCommunicationResult:
        return self.check_building_hub_operation("title", query)

    def check_building_hub(self, address: str) -> ApiCommunicationResult:
        key = self.keys.get("PUBLIC_DATA_API_KEY", "")
        if not key:
            return self._missing_key("건축HUB", "표제부 조회", "PUBLIC_DATA_API_KEY")
        juso_result, rows = self._juso_request(address)
        if not rows:
            return ApiCommunicationResult(
                "건축HUB", "표제부 조회", False, "JUSO_PREREQUISITE_FAILED",
                latency_ms=juso_result.latency_ms,
                detail=f"건축HUB 파라미터 생성 전 JUSO 조회 실패: {juso_result.status}",
            )
        query = self._building_query_from_juso(rows)
        if not query:
            return ApiCommunicationResult(
                "건축HUB", "표제부 조회", False, "PARAMETER_RESOLUTION_FAILED",
                detail="JUSO 응답에서 법정동코드와 지번 본번을 확인하지 못했습니다.",
            )
        return self._check_building_hub_query(query, "표제부 실제주소 연계조회", "title")


__all__ = ["BuildingDiagnosticsMixin"]

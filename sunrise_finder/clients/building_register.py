# -*- coding: utf-8 -*-
"""건축HUB 건축물대장정보 서비스 클라이언트.

v2.0.0에서는 국토교통부 건축HUB 건축물대장정보 서비스의 공식 상세기능
10종 전체를 선택 조회·페이지 순회·제한형 병렬처리할 수 있게 연결한다.
공공데이터포털 활용신청 키가 없거나 주소 파라미터가 부족한 경우에도
UI 전체가 중단되지 않도록 안전 응답을 반환한다.
"""
from __future__ import annotations

from dataclasses import dataclass
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import xml.etree.ElementTree as ET
from typing import Any, Dict, List
from urllib.parse import unquote

import requests

from ..constants import DEFAULT_DELAY_SECONDS
from ..integrations.api_registry import (
    BUILDING_HUB_BASE_URL, BUILDING_HUB_OPERATIONS, BUILDING_HUB_OPERATION_BY_KEY, building_hub_endpoint,
)
from ..security.sanitizer import safe_exception_message
from .http_util import request_with_retry, timeout_for_provider
from ..services.performance_metrics import performance_metrics
from ..services.building_hub_cache import building_hub_operation_cache
from ..services.api_quota_service import api_quota_service


@dataclass
class BuildingRegisterQuery:
    sigungu_code: str = ""
    bjdong_code: str = ""
    plat_gb_cd: str = "0"  # 0: 대지, 1: 산
    bun: str = ""
    ji: str = "0"
    address: str = ""
    source: str = ""
    resolved_road_address: str = ""
    resolved_jibun_address: str = ""

    def is_ready(self) -> bool:
        return bool(self.sigungu_code and self.bjdong_code and self.bun)

    def normalized_bun(self) -> str:
        return str(self.bun or "").strip().zfill(4)

    def normalized_ji(self) -> str:
        return str(self.ji or "0").strip().zfill(4)

    def label(self) -> str:
        return f"sigunguCd={self.sigungu_code}, bjdongCd={self.bjdong_code}, platGbCd={self.plat_gb_cd or '0'}, bun={self.normalized_bun()}, ji={self.normalized_ji()}"


class BuildingRegisterClient:
    """건축물대장 속성 조회용 클라이언트."""

    SUCCESS_RESULT_CODES = {"", "0", "00", "0000", "NORMAL_CODE", "INFO-000"}

    # 외부 API 계약은 integrations.api_registry의 단일 레지스트리에서 가져온다.
    OPERATION_ENDPOINTS = {item.key: item.endpoint_name for item in BUILDING_HUB_OPERATIONS}
    OPERATION_LABELS = {item.key: item.label for item in BUILDING_HUB_OPERATIONS}
    DEFAULT_OPERATIONS = tuple(item.key for item in BUILDING_HUB_OPERATIONS)
    DEFAULT_SELECTED_OPERATIONS = tuple(item.key for item in BUILDING_HUB_OPERATIONS if item.default_selected)
    HEAVY_OPERATIONS = {item.key for item in BUILDING_HUB_OPERATIONS if item.heavy}

    # 건축HUB 신규 PK 전환 이후 실제 응답 필드와 과거 서비스/샘플에서 사용된
    # 별칭을 하나의 표준 키로 병합한다. 원본 필드는 보존하되 UI와 요약 계층은
    # 아래 표준 키만 읽을 수 있어 공급자 필드명 변경에 영향을 덜 받는다.
    OPERATION_FIELD_ALIASES: Dict[str, Dict[str, tuple[str, ...]]] = {
        "sewage": {
            "modeCdNm": ("modeCdNm", "wclfModeCdNm", "wclfKindCdNm", "wclfCdNm"),
            "etcMode": ("etcMode", "etcWclf"),
            "unitGbCdNm": ("unitGbCdNm", "wclfUnit", "unitNm"),
            "capaPsper": ("capaPsper", "wclfCap", "wclfCapa", "capPsper"),
            "capaLube": ("capaLube", "cap", "capLube"),
        },
        "housing_price": {
            "hsprc": ("hsprc", "housePrice", "pblntfPc"),
            "stdDay": ("stdDay", "baseDay", "pblntfDay"),
            "crtnDay": ("crtnDay", "creationDay"),
            "bylotCnt": ("bylotCnt", "outsideParcelCount"),
        },
    }

    def __init__(
        self,
        public_data_key: str = "",
        delay_seconds: float = DEFAULT_DELAY_SECONDS,
        request_timeout: float = 15.0,
        max_retries: int = 1,
    ) -> None:
        self.public_data_key = (public_data_key or "").strip()
        # 공공데이터포털 안내 Service URL: https://apis.data.go.kr/1613000/BldRgstHubService
        self.base_url = BUILDING_HUB_BASE_URL
        self.delay_seconds = delay_seconds
        # 한 지점에서 최대 10개 operation, 도로명주소 한 건에서 여러 관련 대지를
        # 조회할 수 있으므로 재시도 폭증을 막는다. 최초 요청 + 1회 재시도까지만 허용한다.
        self.request_timeout = timeout_for_provider("BUILDING_HUB", request_timeout)
        self.max_retries = max(0, int(max_retries))

    def is_enabled(self) -> bool:
        return bool(self.public_data_key)

    def build_common_params(self, query: BuildingRegisterQuery, page_no: int = 1, num_of_rows: int = 100) -> Dict[str, Any]:
        return {
            "serviceKey": self.public_data_key,
            "sigunguCd": query.sigungu_code,
            "bjdongCd": query.bjdong_code,
            "platGbCd": query.plat_gb_cd or "0",
            "bun": query.normalized_bun(),
            "ji": query.normalized_ji(),
            "numOfRows": int(num_of_rows),
            "pageNo": int(page_no),
            "_type": "json",
        }

    def fetch_operation(
        self, operation: str, query: BuildingRegisterQuery, num_of_rows: int = 100, max_pages: int = 20,
        cancel_callback=None,
    ) -> Dict[str, Any]:
        """단일 건축HUB operation을 호출하고 lenient parser 결과를 반환한다.

        1페이지 응답의 totalCount가 numOfRows보다 크면(고층 집합건물의 층별개요
        등) 추가 페이지를 이어서 가져온다. max_pages는 서비스 오류로 totalCount가
        비정상적으로 큰 값을 반환하는 경우를 대비한 안전 상한이다.
        """
        started_at = time.perf_counter()
        if not self.is_enabled():
            return {"ok": False, "status": "API키없음", "items": [], "total_count": 0, "message": "PUBLIC_DATA_API_KEY가 없어 건축물대장 API 호출을 건너뜁니다."}
        if not query.is_ready():
            return {"ok": False, "status": "파라미터부족", "items": [], "total_count": 0, "message": f"건축물대장 조회 파라미터 부족: {query.label()}"}
        if operation not in BUILDING_HUB_OPERATION_BY_KEY:
            return {"ok": False, "status": "지원하지않음", "items": [], "total_count": 0, "message": f"지원하지 않는 건축HUB 상세기능: {operation}"}
        endpoint = building_hub_endpoint(operation)
        cached = building_hub_operation_cache().get(query, operation, num_of_rows, max_pages)
        if cached is not None:
            api_quota_service().record_cache_hit("BUILDING_HUB", f"{operation}_parcel_cache")
            return cached

        all_items: List[Dict[str, Any]] = []
        page_no = 1
        total_count = 0
        ok = True
        message = ""
        last_status = ""
        try:
            while True:
                if cancel_callback and cancel_callback():
                    return {"ok": False, "status": "사용자중지", "items": all_items, "total_count": total_count, "message": "사용자가 건축HUB 조회를 중지했습니다.", "url": endpoint, "params_summary": query.label(), "truncated": total_count > len(all_items)}
                params = self.build_common_params(query, page_no=page_no, num_of_rows=num_of_rows)
                # 공급자별 2 req/s 속도제어는 request_with_retry의 공통 쿼터 계층에서
                # 단일하게 적용한다. 여기서 별도 sleep을 중복 적용하지 않는다.
                resp = self._get(endpoint, params, cancel_callback=cancel_callback)
                parsed = self._extract_items(resp)
                result_code = str(parsed.get("result_code", "") or "").strip()
                page_items = self._normalize_operation_items(
                    operation, parsed.get("items", []) or []
                )
                # 일부 HUB 응답은 성공 resultCode를 생략하고 body/items만 반환한다.
                page_ok = resp.ok and (result_code in self.SUCCESS_RESULT_CODES or bool(page_items))
                last_status = f"HTTP {resp.status_code}"
                if page_no == 1:
                    ok = page_ok
                    message = parsed.get("result_msg", "") or (resp.text[:500] if not resp.ok else "")
                    total_count = int(parsed.get("total_count", 0) or 0)
                if not page_ok:
                    break
                all_items.extend(page_items)
                if not page_items or len(all_items) >= total_count or page_no >= max_pages:
                    break
                page_no += 1
            fetched_at = time.time()
            result = {
                "ok": ok,
                "status": last_status,
                "items": all_items,
                "total_count": total_count,
                "message": self._friendly_result_message(result_code, message, last_status),
                "result_code": result_code,
                "url": endpoint,
                "params_summary": query.label(),
                "truncated": total_count > len(all_items),
                "from_cache": False,
                "cache_created_at": fetched_at,
                "cache_expires_at": 0,
                "cache_age_seconds": 0,
            }
            performance_metrics().record(
                "building_hub", operation, (time.perf_counter() - started_at) * 1000.0,
                ok=bool(ok), status=last_status, size=len(all_items),
            )
            building_hub_operation_cache().put(query, operation, num_of_rows, max_pages, result)
            return result
        except Exception as exc:
            performance_metrics().record(
                "building_hub", operation, (time.perf_counter() - started_at) * 1000.0,
                ok=False, status=type(exc).__name__, size=len(all_items),
            )
            return {
                "ok": False, "status": "요청오류", "items": all_items, "total_count": total_count,
                "message": self._friendly_exception_message(exc), "result_code": type(exc).__name__,
                "url": endpoint, "params_summary": query.label(),
            }

    @classmethod
    def _normalize_operation_items(
        cls, operation: str, rows: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """업무별 핵심값을 공급자 최신 필드명으로 정규화한다.

        건축HUB는 신규 PK 전환 과정에서 오수정화시설과 주택가격 필드명이
        과거 예제와 달라졌다. 표시 계층이 대장 공통 필드만 보여주는 일을 막기
        위해 최신 공식 필드를 표준키로 사용하고 과거 별칭은 호환 입력으로만
        수용한다.
        """
        aliases = cls.OPERATION_FIELD_ALIASES.get(str(operation or ""), {})
        if not aliases:
            return [dict(row) for row in rows if isinstance(row, dict)]
        normalized: List[Dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = dict(row)
            for canonical, candidates in aliases.items():
                if item.get(canonical) not in (None, ""):
                    continue
                for candidate in candidates:
                    value = item.get(candidate)
                    if value not in (None, ""):
                        item[canonical] = value
                        break
            normalized.append(item)
        return normalized

    @staticmethod
    def _friendly_result_message(result_code: str, message: str, status: str = "") -> str:
        raw = str(message or "").strip()
        code = str(result_code or "").strip().upper()
        upper = raw.upper()
        if code in {"SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "30", "31", "ERROR-300"} or "SERVICE KEY" in upper:
            return "건축HUB 활용신청 또는 인증키 승인 상태를 확인하세요."
        if code in {"LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR", "22"} or "LIMIT" in upper:
            return "건축HUB API 호출 한도를 초과했습니다."
        if code in {"DEADLINE_HAS_EXPIRED_ERROR", "12"}:
            return "건축HUB 서버 처리시간이 초과되었습니다. 잠시 후 다시 조회하세요."
        if raw:
            return raw[:500]
        return str(status or "건축HUB 응답 오류")[:500]

    @staticmethod
    def _friendly_exception_message(exc: BaseException) -> str:
        raw = safe_exception_message(exc)
        upper = raw.upper()
        if "CONNECTION" in upper or "HTTPSCONNECTIONPOOL" in upper:
            return "건축HUB 서버 연결이 일시적으로 끊겼습니다. 제한 재시도 후에도 연결되지 않았습니다."
        if "TIMEOUT" in upper:
            return "건축HUB 서버 응답시간이 초과되었습니다. 잠시 후 다시 조회하세요."
        if "회로" in raw:
            return "연속 연결 실패로 건축HUB 요청을 잠시 중지했습니다. 약 30초 후 다시 조회하세요."
        return raw[:500]

    def _get(self, endpoint: str, params: Dict[str, Any], cancel_callback=None) -> requests.Response:
        """serviceKey 이중 인코딩을 줄이기 위한 GET 래퍼.

        공공데이터포털 키는 사용자에 따라 디코딩 키 또는 이미 인코딩된 키가
        입력될 수 있다. `%`가 포함된 인코딩 키는 params로 넘기면 이중 인코딩될
        수 있어 URL query에 serviceKey를 직접 붙이고 나머지 파라미터만 params로
        전달한다.
        """
        safe_params = dict(params)
        service_key = str(safe_params.get("serviceKey", "") or "")
        # 이미 URL 인코딩된 공공데이터 키는 한 번 디코딩한 뒤 requests params에 맡긴다.
        # 키를 URL 문자열에 직접 연결하지 않아 예외·traceback에 원문이 남을 가능성을 줄인다.
        if "%" in service_key:
            safe_params["serviceKey"] = unquote(service_key)
        return request_with_retry(
            "GET", endpoint, params=safe_params, timeout=self.request_timeout,
            max_retries=self.max_retries, cancel_callback=cancel_callback, provider="BUILDING_HUB",
            operation=endpoint.rsplit("/", 1)[-1], use_cache=False,
        )

    def fetch_title_info(self, query: BuildingRegisterQuery) -> Dict[str, Any]:
        return self.fetch_operation("title", query)

    def fetch_recap_title_info(self, query: BuildingRegisterQuery) -> Dict[str, Any]:
        return self.fetch_operation("recap_title", query)

    def fetch_floor_info(self, query: BuildingRegisterQuery) -> Dict[str, Any]:
        return self.fetch_operation("floor", query, num_of_rows=100)

    def fetch_sewage_info(self, query: BuildingRegisterQuery) -> Dict[str, Any]:
        return self.fetch_operation("sewage", query)

    def fetch_all(
        self,
        query: BuildingRegisterQuery,
        *,
        operations=None,
        cancel_callback=None,
        progress_callback=None,
        max_workers: int = 2,
    ) -> Dict[str, Dict[str, Any]]:
        """선택한 건축HUB 10종 상세기능을 제한형 병렬 조회한다."""
        requested = list(self.DEFAULT_OPERATIONS if operations is None else operations)
        selected: list[str] = []
        for key in requested:
            key = str(key or "").strip()
            if key in self.OPERATION_ENDPOINTS and key not in selected:
                selected.append(key)
        if not selected:
            return {}

        def call_operation(key: str) -> Dict[str, Any]:
            # 응답량이 큰 상세기능도 100건 단위 페이지 순회를 사용한다.
            return self.fetch_operation(key, query, num_of_rows=100, cancel_callback=cancel_callback)

        # 공공데이터포털 페이지에는 일일 트래픽 한도만 명시되어 있고 초당 제한은
        # 별도로 고지되지 않는다. Finder는 자체적으로 2 req/s를 유지하면서 최대 2개의
        # 요청만 겹쳐 서버 응답 대기시간을 숨긴다. 요청 시작 간격은 공통 쿼터 계층이
        # 0.5초 이상으로 제한하므로 무제한 병렬 호출은 발생하지 않는다.
        worker_count = max(1, min(2, int(max_workers or 1), len(selected)))
        results: Dict[str, Dict[str, Any]] = {}
        completed = 0

        def terminal_failure(result: Dict[str, Any]) -> bool:
            if bool(result.get("ok")):
                return False
            code = str(result.get("result_code", "") or "").upper()
            status = str(result.get("status", "") or "").upper()
            message = str(result.get("message", "") or "").upper()
            markers = (
                "SERVICE_KEY_IS_NOT_REGISTERED", "LIMITED_NUMBER_OF_SERVICE_REQUESTS",
                "UNAUTHORIZED", "FORBIDDEN", "INVALID SERVICE KEY", "API 호출 한도",
                "활용신청", "인증키", "HTTP 401", "HTTP 403", "HTTP 429",
            )
            return any(marker in code or marker in status or marker in message for marker in markers)

        def skipped_result(reason: str) -> Dict[str, Any]:
            return {
                "ok": False, "status": "선행오류중단", "items": [], "total_count": 0,
                "message": reason, "result_code": "FAIL_FAST_SKIPPED",
            }

        if worker_count == 1:
            stop_reason = ""
            for key in selected:
                if cancel_callback and cancel_callback():
                    break
                if stop_reason:
                    results[key] = skipped_result(stop_reason)
                else:
                    results[key] = call_operation(key)
                    if terminal_failure(results[key]):
                        stop_reason = (
                            f"{self.OPERATION_LABELS[key]}에서 인증·할당량 오류가 확인되어 "
                            "나머지 건축HUB 요청을 중단했습니다."
                        )
                completed += 1
                if progress_callback:
                    progress_callback(completed, len(selected), self.OPERATION_LABELS[key])
            return {key: results[key] for key in selected if key in results}

        # 모든 작업을 한 번에 큐에 넣지 않고 최대 2개만 순환 제출한다. 인증키 오류나
        # 429가 나오면 아직 시작하지 않은 요청은 즉시 차단해 호출량과 대기시간을 줄인다.
        stop_reason = ""
        next_index = 0
        pending = {}
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="sf-hub-op") as executor:
            def submit_next() -> None:
                nonlocal next_index
                while not stop_reason and len(pending) < worker_count and next_index < len(selected):
                    key = selected[next_index]
                    next_index += 1
                    pending[executor.submit(call_operation, key)] = key

            submit_next()
            while pending:
                if cancel_callback and cancel_callback():
                    for future in pending:
                        future.cancel()
                    break
                done, _ = wait(tuple(pending), return_when=FIRST_COMPLETED)
                for future in done:
                    key = pending.pop(future)
                    try:
                        result = future.result()
                    except Exception as exc:
                        result = {
                            "ok": False, "status": "요청오류", "items": [], "total_count": 0,
                            "message": str(exc), "result_code": type(exc).__name__,
                        }
                    results[key] = result
                    completed += 1
                    if progress_callback:
                        progress_callback(completed, len(selected), self.OPERATION_LABELS[key])
                    if not stop_reason and terminal_failure(result):
                        stop_reason = (
                            f"{self.OPERATION_LABELS[key]}에서 인증·할당량 오류가 확인되어 "
                            "나머지 건축HUB 요청을 중단했습니다."
                        )
                if stop_reason:
                    for future in pending:
                        future.cancel()
                else:
                    submit_next()

        if stop_reason:
            for key in selected:
                if key not in results:
                    results[key] = skipped_result(stop_reason)
        return {key: results[key] for key in selected if key in results}

    @staticmethod
    def _extract_items(resp: requests.Response) -> Dict[str, Any]:
        text = resp.text or ""

        def normalize_items(value: Any) -> List[Dict[str, Any]]:
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
            if isinstance(value, dict):
                if "item" in value:
                    return normalize_items(value.get("item"))
                # 단일 item 객체가 items 위치에 직접 오는 변형 응답
                if any(k in value for k in ("platPlc", "mgmBldrgstPk", "bldNm", "mainPurpsCdNm", "flrNoNm")):
                    return [value]
            return []

        # JSON 요청을 했더라도 공공데이터 오류는 XML로 내려올 수 있으므로 양쪽 허용한다.
        try:
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("JSON root is not object")
            response = data.get("response", data)
            header = response.get("header", {}) if isinstance(response, dict) else {}
            body = response.get("body", {}) if isinstance(response, dict) else {}
            if not isinstance(body, dict):
                body = {}
            rows = normalize_items(body.get("items", body.get("item", [])))
            total_raw = body.get("totalCount", body.get("total_count", len(rows)))
            try:
                total_count = int(str(total_raw or len(rows)).replace(",", ""))
            except Exception:
                total_count = len(rows)
            result_code = str(header.get("resultCode", header.get("result_code", "")) or "")
            result_msg = str(header.get("resultMsg", header.get("result_msg", "")) or "")
            # 공공데이터포털 인증 오류 JSON이 response.header가 아닌 별도 키로 오는 경우
            if not result_code:
                result_code = str(data.get("resultCode", data.get("code", "")) or "")
            if not result_msg:
                result_msg = str(data.get("resultMsg", data.get("message", "")) or "")
            return {
                "items": rows,
                "total_count": total_count,
                "result_code": result_code,
                "result_msg": result_msg,
            }
        except Exception:
            pass

        try:
            root = ET.fromstring(text.encode("utf-8"))
            rows = [{child.tag: child.text or "" for child in list(node)} for node in root.findall(".//item")]
            total = root.findtext(".//totalCount") or str(len(rows))
            return {
                "items": rows,
                "total_count": int(str(total or len(rows)).replace(",", "")),
                "result_code": root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or "",
                "result_msg": root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg") or root.findtext(".//errMsg") or "",
            }
        except Exception:
            return {
                "items": [],
                "total_count": 0,
                "result_code": "PARSE_ERROR",
                "result_msg": text[:500],
            }


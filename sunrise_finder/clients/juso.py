# -*- coding: utf-8 -*-
"""도로명주소 API 클라이언트."""
from __future__ import annotations

import time
from typing import List, Tuple

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

from ..constants import DEFAULT_DELAY_SECONDS, HTTP_MAX_RETRIES, REQUEST_TIMEOUT
from ..models import ApiLog, CandidateAddress
from ..utils.text import normalize_address_text, safe_get
from ..security.sanitizer import safe_exception_message
from .http_util import request_with_retry, timeout_for_provider


class JusoClient:
    def __init__(
        self, api_key: str, delay_seconds: float = DEFAULT_DELAY_SECONDS,
        request_timeout: int = REQUEST_TIMEOUT, max_retries: int = HTTP_MAX_RETRIES,
    ):
        self.api_key = api_key
        self.delay_seconds = delay_seconds
        self.request_timeout = timeout_for_provider("JUSO", request_timeout)
        self.max_retries = max(0, int(max_retries))
        self.base_url = "https://business.juso.go.kr/addrlink/addrLinkApi.do"

    def search_address(
        self,
        keyword: str,
        row_id: int = 0,
        historical: bool = False,
        count_per_page: int = 50,
    ) -> Tuple[List[CandidateAddress], List[ApiLog]]:
        """현행 또는 변동주소를 조회한다.

        건축물대장 파라미터 생성은 현행 지번/법정동코드가 우선이므로
        historical=False를 먼저 사용하고, 과거 주소 추적에서만 hstryYn=Y를 사용한다.
        """
        keyword = normalize_address_text(keyword)
        label = "도로명주소 변동주소 검색" if historical else "도로명주소 현행주소 검색"
        hstry_yn = "Y" if historical else "N"
        logs: List[ApiLog] = []
        if requests is None:
            logs.append(ApiLog(row_id, label, "JUSO", keyword, "ERROR", 0, "", "requests 패키지가 없습니다."))
            return [], logs
        if not self.api_key:
            logs.append(ApiLog(row_id, label, "JUSO", keyword, "NO_KEY", 0, "", "도로명주소 API 키 없음"))
            return [], logs

        params = {
            "confmKey": self.api_key,
            "currentPage": 1,
            "countPerPage": min(max(int(count_per_page), 1), 100),
            "keyword": keyword,
            "resultType": "json",
            "hstryYn": hstry_yn,
            "firstSort": "none",
            # 도로명주소 한 건에 연결된 모든 관련지번(relJibun)을 받는다.
            # 건축HUB는 지번 코드 기반이므로 이 값이 없으면 대표지번 한 건만
            # 조회되어 복수 대지 건축물의 결과가 누락될 수 있다.
            "addInfoYn": "Y",
        }
        try:
            time.sleep(self.delay_seconds)
            resp = request_with_retry(
                "GET", self.base_url, params=params,
                timeout=self.request_timeout, max_retries=self.max_retries,
                provider="JUSO", operation="historical_address" if historical else "address_search",
            )
            http_status = f"HTTP {resp.status_code}"
            if resp.status_code != 200:
                logs.append(ApiLog(row_id, label, "JUSO", f"keyword={keyword}, hstryYn={hstry_yn}", http_status, 0, "", resp.text[:500]))
                return [], logs
            data = resp.json()
        except Exception as exc:
            logs.append(ApiLog(
                row_id, label, "JUSO", f"keyword={keyword}, hstryYn={hstry_yn}",
                "EXCEPTION", 0, "", safe_exception_message(exc),
            ))
            return [], logs

        common = safe_get(data, "results", "common", default={}) or {}
        juso_list = safe_get(data, "results", "juso", default=[]) or []
        if isinstance(juso_list, dict):
            juso_list = [juso_list]
        total_count = int(str(common.get("totalCount", 0) or 0).replace(",", "") or 0)
        error_code = str(common.get("errorCode", "") or "")
        error_message = str(common.get("errorMessage", "") or "")

        candidates: List[CandidateAddress] = []
        for i, item in enumerate(juso_list, start=1):
            candidates.append(CandidateAddress(
                row_id=row_id,
                original_input=keyword,
                candidate_no=i,
                road_addr=item.get("roadAddr", "") or item.get("roadAddrPart1", ""),
                jibun_addr=item.get("jibunAddr", ""),
                adm_cd=item.get("admCd", ""),
                rn_mgt_sn=item.get("rnMgtSn", ""),
                bd_mgt_sn=item.get("bdMgtSn", ""),
                zip_no=item.get("zipNo", ""),
                emd_nm=item.get("emdNm", ""),
                li_nm=item.get("liNm", ""),
                lnbr_mnnm=item.get("lnbrMnnm", ""),
                lnbr_slno=item.get("lnbrSlno", ""),
                rel_jibun=item.get("relJibun", ""),
                mt_yn=item.get("mtYn", ""),
                si_nm=item.get("siNm", ""),
                sgg_nm=item.get("sggNm", ""),
            ))

        logs.append(ApiLog(
            row_id=row_id,
            step=label,
            api_name="JUSO",
            request_summary=f"keyword={keyword}, hstryYn={hstry_yn}",
            response_status=f"HTTP 200, {error_code} {error_message}".strip(),
            result_count=total_count if total_count else len(candidates),
            selected_candidate="",
            memo=f"반환후보 {len(candidates)}건",
        ))
        return candidates, logs

    def search_changed_address(self, keyword: str, row_id: int = 0) -> Tuple[List[CandidateAddress], List[ApiLog]]:
        return self.search_address(keyword, row_id=row_id, historical=True)

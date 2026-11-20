# -*- coding: utf-8 -*-
"""VWorld/JUSO 이후 선택형 다중 API 보조 검색 엔진."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from time import perf_counter
from typing import Callable, List, Tuple

from ..clients.kakao import KakaoLocalClient
from ..clients.public_data import PublicDataLegalDongClient
from ..clients.tmap import TMapClient
from ..constants import HTTP_MAX_RETRIES, REQUEST_TIMEOUT
from ..models import ApiLog, ProviderCandidate, SearchResult
from .candidate_ranker import select_representative

class MultiProviderResolver:
    def __init__(
        self,
        public_data_key: str = "",
        kakao_key: str = "",
        tmap_key: str = "",
        delay_seconds: float = 0.05,
        interactive: bool = False,
    ):
        # 단건 장소검색은 응답성이 중요하다. 과거에는 공공데이터 검증→Kakao 키워드/주소
        # →TMAP POI/주소→역지오코딩→가까운도로찾기를 순차 호출해 최악의 경우 수십 초가
        # 소요됐다. interactive 모드에서는 핵심 POI 2개 API만 병렬 호출하고, 보조 정보는
        # 후속 업무(건축물대장/지도)에서 필요할 때 계산한다.
        self.interactive = bool(interactive)
        request_timeout = 5 if self.interactive else REQUEST_TIMEOUT
        max_retries = 0 if self.interactive else HTTP_MAX_RETRIES
        effective_delay = 0.0 if self.interactive else delay_seconds
        self.public_data = PublicDataLegalDongClient(public_data_key, delay_seconds=effective_delay)
        self.kakao = KakaoLocalClient(
            kakao_key, delay_seconds=effective_delay, request_timeout=request_timeout, max_retries=max_retries
        )
        self.tmap = TMapClient(
            tmap_key, delay_seconds=effective_delay, request_timeout=request_timeout, max_retries=max_retries
        )
        self.public_data_key = public_data_key
        self.kakao_key = kakao_key
        self.tmap_key = tmap_key

    def has_any_provider(self) -> bool:
        return bool(self.public_data_key or self.kakao_key or self.tmap_key)

    @staticmethod
    def _quota_cascade_enabled() -> bool:
        try:
            from .app_settings_service import AppSettingsService
            return bool(AppSettingsService.load().quota_aware_provider_cascade)
        except Exception:
            return True

    @staticmethod
    def _merge_parallel_calls(
        calls: List[Tuple[str, Callable[[], Tuple[List[ProviderCandidate], List[ApiLog]]]]],
        row_id: int,
        query: str,
    ) -> Tuple[List[ProviderCandidate], List[ApiLog]]:
        """독립 공급자 조회를 병렬 실행한다.

        한 공급자 장애가 다른 공급자의 정상 후보를 막지 않도록 예외를 공급자 로그로
        격리한다. 호출 수가 1개면 스레드 생성 없이 직접 실행한다.
        """
        candidates: List[ProviderCandidate] = []
        logs: List[ApiLog] = []
        if not calls:
            return candidates, logs
        if len(calls) == 1:
            name, call = calls[0]
            try:
                cands, call_logs = call()
                candidates.extend(cands or [])
                logs.extend(call_logs or [])
            except Exception as exc:
                logs.append(ApiLog(row_id, "장소 병렬검색", name, query, "EXCEPTION", 0, "", str(exc)))
            return candidates, logs

        with ThreadPoolExecutor(max_workers=len(calls), thread_name_prefix="sunrise-poi") as executor:
            future_map = {executor.submit(call): name for name, call in calls}
            for future in as_completed(future_map):
                name = future_map[future]
                try:
                    cands, call_logs = future.result()
                    candidates.extend(cands or [])
                    logs.extend(call_logs or [])
                except Exception as exc:
                    logs.append(ApiLog(row_id, "장소 병렬검색", name, query, "EXCEPTION", 0, "", str(exc)))

        provider_order = {"Kakao": 0, "TMAP": 1}
        candidates.sort(key=lambda c: (provider_order.get(c.provider, 9), int(c.candidate_no or 0)))
        for index, cand in enumerate(candidates, start=1):
            cand.candidate_no = index
        return candidates, logs

    @staticmethod
    def _result_from_selected(
        query: str,
        row_id: int,
        selected: ProviderCandidate,
        provider_candidates: List[ProviderCandidate],
        reason: str,
        max_dist: float,
        elapsed_ms: int,
    ) -> SearchResult:
        result = SearchResult(
            row_id=row_id, original_input=query, input_type="장소/POI", representative_row_id=str(row_id)
        )
        result.point_name = selected.name or query
        result.status = "성공_장소검색_고속병렬"
        result.method = "Kakao/TMAP POI 병렬검색"
        result.matched_address = selected.display_address()
        result.road_address = selected.road_address
        result.jibun_address = selected.jibun_address or selected.address
        result.x = selected.x
        result.y = selected.y
        result.crs = "WGS84"
        result.candidate_count = len(provider_candidates)
        result.memo = f"{reason} | 장소검색 {elapsed_ms}ms"
        result.representative_provider = selected.provider
        result.provider_summary = ", ".join(sorted({c.provider for c in provider_candidates}))
        result.legal_dong_code = selected.legal_dong_code
        result.kakao_result = "후보있음" if any(c.provider == "Kakao" for c in provider_candidates) else "후보없음/미사용"
        result.tmap_result = "후보있음" if any(c.provider == "TMAP" for c in provider_candidates) else "후보없음/미사용"
        result.candidate_distance_m = f"{max_dist:.1f}"
        result.confidence_score = str(selected.score)
        return result

    def resolve_place_fast(
        self, query: str, row_id: int = 0
    ) -> Tuple[SearchResult | None, List[ProviderCandidate], List[ApiLog]]:
        """시설명 검색을 무료 쿼터 우선의 단계형 공급자 호출로 수행한다.

        기본값은 Kakao 1차 조회 후 자동확정이 안 될 때만 TMAP을 보강한다. 설정에서
        단계형 호출을 끈 경우에만 두 공급자를 병렬 호출한다.
        """
        started = perf_counter()
        candidates: List[ProviderCandidate] = []
        logs: List[ApiLog] = []
        cascade = self._quota_cascade_enabled()

        if not cascade:
            calls: List[Tuple[str, Callable]] = []
            if self.kakao_key:
                calls.append(("Kakao", lambda: self.kakao.search_keyword(query, row_id=row_id, size=10)))
            if self.tmap_key:
                calls.append(("TMAP", lambda: self.tmap.search_poi(query, row_id=row_id, count=10)))
            candidates, logs = self._merge_parallel_calls(calls, row_id, query)
        else:
            if self.kakao_key:
                kc, kl = self.kakao.search_keyword(query, row_id=row_id, size=10)
                candidates.extend(kc)
                logs.extend(kl)
                selected, reason, max_dist = select_representative(query, candidates)
                if selected:
                    elapsed_ms = int(round((perf_counter() - started) * 1000.0))
                    result = self._result_from_selected(query, row_id, selected, candidates, reason, max_dist, elapsed_ms)
                    result.status = "성공_장소검색_쿼터절약"
                    result.method = "Kakao 우선·TMAP 조건부"
                    logs.append(ApiLog(row_id, "쿼터절약 후보선정", "Kakao", query, "SELECTED", len(candidates), selected.display_address(), f"TMAP 호출 생략; {reason}"))
                    return result, candidates, logs
            if self.tmap_key:
                tc, tl = self.tmap.search_poi(query, row_id=row_id, count=10)
                candidates.extend(tc)
                logs.extend(tl)

        selected, reason, max_dist = select_representative(query, candidates)
        primary_responded = any("HTTP 200" in str(log.response_status or "") for log in logs)
        if not selected and not candidates and primary_responded:
            # 주소형 입력 가능성이 있을 때도 Kakao를 먼저 사용하고 필요한 경우에만 TMAP 지오코딩을 쓴다.
            if self.kakao_key:
                extra, extra_logs = self.kakao.search_address(query, row_id=row_id, size=10)
                candidates.extend(extra); logs.extend(extra_logs)
                selected, reason, max_dist = select_representative(query, candidates)
            if not selected and self.tmap_key:
                extra, extra_logs = self.tmap.geocode_full_address(query, row_id=row_id)
                candidates.extend(extra); logs.extend(extra_logs)
                selected, reason, max_dist = select_representative(query, candidates)

        for index, cand in enumerate(candidates, start=1):
            cand.candidate_no = index
        elapsed_ms = int(round((perf_counter() - started) * 1000.0))
        if not selected:
            logs.append(ApiLog(row_id, "쿼터절약 장소검색 후보선정", "Kakao/TMAP", query, "REVIEW_REQUIRED", len(candidates), "", f"{reason}; elapsed={elapsed_ms}ms"))
            return None, candidates, logs
        result = self._result_from_selected(query, row_id, selected, candidates, reason, max_dist, elapsed_ms)
        result.status = "성공_장소검색_쿼터절약"
        result.method = "Kakao 우선·TMAP 조건부" if cascade else "Kakao/TMAP 병렬검색"
        logs.append(ApiLog(row_id, "쿼터절약 장소검색 후보선정", "Kakao/TMAP", query, "SELECTED", len(candidates), selected.display_address(), f"{reason}; elapsed={elapsed_ms}ms"))
        return result, candidates, logs

    def resolve_address(
        self, query: str, row_id: int = 0, include_keyword: bool = True, place_first: bool = False
    ) -> Tuple[SearchResult | None, List[ProviderCandidate], List[ApiLog]]:
        """Kakao 우선, TMAP·공공데이터 조건부의 주소 보조검색."""
        logs: List[ApiLog] = []
        provider_candidates: List[ProviderCandidate] = []
        cascade = self._quota_cascade_enabled()

        if self.kakao_key:
            kakao_calls = ([self.kakao.search_keyword] if place_first and include_keyword else []) + [self.kakao.search_address]
            if include_keyword and not place_first:
                kakao_calls.append(self.kakao.search_keyword)
            # 단계형 모드에서는 첫 조회로 자동확정되면 같은 공급자의 두 번째 조회도 생략한다.
            for call in kakao_calls:
                cands, call_logs = call(query, row_id=row_id)
                logs.extend(call_logs); provider_candidates.extend(cands)
                selected, reason, max_dist = select_representative(query, provider_candidates)
                if cascade and selected:
                    break
        else:
            logs.append(ApiLog(row_id, "Kakao 보조검색", "Kakao", query, "NO_KEY", 0, "", "키 없음으로 건너뜀"))

        selected, reason, max_dist = select_representative(query, provider_candidates)
        if self.tmap_key and (not cascade or not selected):
            tmap_calls = ([self.tmap.search_poi] if place_first and include_keyword else []) + [self.tmap.geocode_full_address]
            if include_keyword and not place_first:
                tmap_calls.append(self.tmap.search_poi)
            for call in tmap_calls:
                cands, call_logs = call(query, row_id=row_id)
                logs.extend(call_logs); provider_candidates.extend(cands)
                selected, reason, max_dist = select_representative(query, provider_candidates)
                if cascade and selected:
                    break
        elif not self.tmap_key:
            logs.append(ApiLog(row_id, "TMAP 보조검색", "TMAP", query, "NO_KEY", 0, "", "키 없음으로 건너뜀"))

        for index, cand in enumerate(provider_candidates, start=1):
            cand.candidate_no = index
        selected, reason, max_dist = select_representative(query, provider_candidates)
        if not selected:
            logs.append(ApiLog(row_id, "다중 API 후보선정", "MULTI_PROVIDER", query, "REVIEW_REQUIRED", len(provider_candidates), "", reason))
            return None, provider_candidates, logs

        # 법정동 검증은 대표 후보가 결정된 뒤 1회만 호출한다.
        public_validation = ""; legal_code = ""; legal_validity = ""
        if self.public_data_key:
            validation_query = selected.jibun_address or selected.road_address or selected.address or query
            public_validation, legal_code, legal_validity, vlogs = self.public_data.validate_address(validation_query, row_id=row_id)
            logs.extend(vlogs)
            if legal_code and not selected.legal_dong_code:
                selected.legal_dong_code = legal_code
        else:
            logs.append(ApiLog(row_id, "공공데이터 법정동 검증", "PUBLIC_DATA", query, "NO_KEY", 0, "", "키 없음으로 건너뜀"))

        # 건축HUB에 필요한 지번·법정동이 비어 있을 때만 역지오코딩한다.
        if self.kakao_key and selected.xy_tuple() and not (selected.jibun_address and selected.legal_dong_code):
            xy = selected.xy_tuple()
            reverse_data, reverse_logs = self.kakao.reverse_coord(xy[0], xy[1], row_id=row_id)
            logs.extend(reverse_logs)
            docs = (reverse_data or {}).get("documents", []) if isinstance(reverse_data, dict) else []
            if docs:
                first = docs[0] or {}; addr = first.get("address") or {}; road = first.get("road_address") or {}
                if isinstance(addr, dict):
                    selected.jibun_address = selected.jibun_address or str(addr.get("address_name", "") or "")
                    selected.legal_dong_code = selected.legal_dong_code or str(addr.get("b_code", "") or "")
                if isinstance(road, dict):
                    selected.road_address = selected.road_address or str(road.get("address_name", "") or "")

        result = SearchResult(row_id=row_id, original_input=query, input_type="장소/POI" if place_first else "주소", representative_row_id=str(row_id))
        result.point_name = selected.name or query
        result.status = "성공_다중API_쿼터절약"
        result.method = "Kakao 우선·TMAP/공공데이터 조건부"
        result.matched_address = selected.display_address()
        result.road_address = selected.road_address
        result.jibun_address = selected.jibun_address or selected.address
        result.x = selected.x; result.y = selected.y; result.crs = "WGS84"
        result.candidate_count = len(provider_candidates)
        result.memo = f"{reason} | 불필요 공급자 호출 생략"
        result.representative_provider = selected.provider
        result.provider_summary = ", ".join(sorted({c.provider for c in provider_candidates}))
        result.legal_dong_code = selected.legal_dong_code or legal_code
        result.public_data_validation = public_validation or legal_validity
        result.kakao_result = "후보있음" if any(c.provider == "Kakao" for c in provider_candidates) else "후보없음/미사용"
        result.tmap_result = "후보있음" if any(c.provider == "TMAP" for c in provider_candidates) else "후보없음/미사용"
        result.candidate_distance_m = f"{max_dist:.1f}"
        result.confidence_score = str(selected.score)
        logs.append(ApiLog(row_id, "다중 API 후보선정", "MULTI_PROVIDER", query, "SELECTED", len(provider_candidates), selected.display_address(), reason))
        return result, provider_candidates, logs

    def reverse_coord(self, x: float, y: float, row_id: int = 0) -> Tuple[SearchResult | None, List[ApiLog]]:
        logs: List[ApiLog] = []
        matched = ""; kakao_status = "미사용"; tmap_status = "미사용"
        if self.kakao_key:
            data, klogs = self.kakao.reverse_coord(x, y, row_id=row_id); logs.extend(klogs)
            docs = (data or {}).get("documents", []) if isinstance(data, dict) else []
            if docs:
                first = docs[0]; road = first.get("road_address") or {}; addr = first.get("address") or {}
                matched = (road.get("address_name") if isinstance(road, dict) else "") or (addr.get("address_name") if isinstance(addr, dict) else "")
                kakao_status = "성공"
            else:
                kakao_status = "후보없음"
        if self.tmap_key and (not matched or not self._quota_cascade_enabled()):
            data, tlogs = self.tmap.reverse_coord(x, y, row_id=row_id); logs.extend(tlogs)
            addr = ((data or {}).get("addressInfo", {}) or {}).get("fullAddress", "") if isinstance(data, dict) else ""
            matched = matched or addr; tmap_status = "성공" if addr else "후보없음"
        if not matched:
            return None, logs
        result = SearchResult(row_id=row_id, original_input=f"{x}, {y}", input_type="좌표", representative_row_id=str(row_id))
        result.status = "성공_다중API_좌표주소변환"; result.method = "Kakao 우선·TMAP 조건부"
        result.matched_address = matched; result.x = str(x); result.y = str(y); result.crs = "WGS84"
        result.kakao_result = kakao_status; result.tmap_result = tmap_status
        result.representative_provider = "Kakao" if kakao_status == "성공" else "TMAP"
        result.provider_summary = ", ".join(p for p, ok in [("Kakao", kakao_status == "성공"), ("TMAP", tmap_status == "성공")] if ok)
        return result, logs


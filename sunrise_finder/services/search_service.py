# -*- coding: utf-8 -*-
"""주소·좌표 검색 오케스트레이션 서비스."""
from __future__ import annotations

from copy import deepcopy
import re
from typing import Any, Dict, List, Optional, Tuple

from ..clients.juso import JusoClient
from ..clients.vworld import VWorldClient
from ..constants import DEFAULT_DELAY_SECONDS
from ..db.geocode_cache import GeocodeCacheStore
from ..models import ApiLog, BatchState, CandidateAddress, ProviderCandidate, SearchResult
from ..services.historical_resolver import HistoricalAddressResolver
from ..services.coordinate_service import enrich_search_result_tm
from ..services.multi_provider_resolver import MultiProviderResolver
from ..services.candidate_ranker import is_likely_poi_query
from ..utils.paths import app_base_dir
from ..utils.text import (
    build_search_key,
    candidate_score_and_reason,
    extract_structural_tokens,
    looks_like_coordinate,
    normalize_address_text,
    normalize_space,
    parse_coordinate_pair,
)

class AddressSearchService:
    def __init__(
        self,
        vworld_key: str = "",
        juso_key: str = "",
        public_data_key: str = "",
        kakao_key: str = "",
        tmap_key: str = "",
        speed_mode: str = "stable",
        historical_mode: bool = False,
        multi_provider_mode: bool = True,
        validate_legal_dong: bool = False,
        search_preference: str = "auto",
        interactive: bool = False,
    ):
        delay = DEFAULT_DELAY_SECONDS if speed_mode == "stable" else 0.01
        self.interactive = bool(interactive)
        request_timeout = 6 if self.interactive else None
        max_retries = 0 if self.interactive else None
        vworld_kwargs = {"delay_seconds": 0.0 if self.interactive else delay}
        juso_kwargs = {"delay_seconds": 0.0 if self.interactive else delay}
        if request_timeout is not None:
            vworld_kwargs.update({"request_timeout": request_timeout, "max_retries": max_retries})
            juso_kwargs.update({"request_timeout": request_timeout, "max_retries": max_retries})
        self.vworld = VWorldClient(vworld_key, **vworld_kwargs)
        self.juso = JusoClient(juso_key, **juso_kwargs)
        self.historical_mode = bool(historical_mode)
        self.historical_resolver = HistoricalAddressResolver() if self.historical_mode else None
        # multi_provider_mode: VWorld/JUSO가 "실패"했을 때만 Kakao/TMAP으로 보조 조회한다(성공 경로에는 영향 없음).
        self.multi_provider_mode = bool(multi_provider_mode)
        # validate_legal_dong: VWorld가 이미 "성공"한 결과에도 공공데이터포털 법정동코드 조회를
        # 추가로 1회 더 호출해 교차검증한다. 매 건마다 별도 API 왕복이 추가되어 배치 속도가
        # 크게 느려지므로 기본값은 False. 필요할 때만 명시적으로 켠다.
        self.validate_legal_dong = bool(validate_legal_dong)
        self.search_preference = str(search_preference or "auto").strip().lower()
        if self.search_preference not in {"auto", "address", "place"}:
            self.search_preference = "auto"
        self.multi_provider = MultiProviderResolver(
            public_data_key, kakao_key, tmap_key, delay_seconds=delay, interactive=self.interactive
        )
        self.cache: Dict[str, SearchResult] = {}
        self.cache_logs: Dict[str, List[ApiLog]] = {}
        self.cache_candidates: Dict[str, List[CandidateAddress]] = {}
        self.cache_provider_candidates: Dict[str, List[ProviderCandidate]] = {}
        # 세션 간 재사용을 위한 영속 캐시. 실행폴더 하위 cache/ 에 SQLite로 저장하며,
        # 초기화에 실패해도(권한 등) enabled=False로 조용히 비활성화되고 검색 흐름은 그대로 동작한다.
        try:
            self.persistent_cache = GeocodeCacheStore(app_base_dir() / "cache" / "geocode_cache.sqlite3")
        except Exception:
            self.persistent_cache = None

    def search_any(self, value: str, row_id: int) -> BatchState:
        value = normalize_space(value)
        if not value:
            result = SearchResult(row_id, value, status="실패_입력형식오류", memo="빈 입력값")
            return BatchState(results=[result])
        if looks_like_coordinate(value):
            state = self.search_coordinate(value, row_id)
        else:
            state = self.search_address(value, row_id)
        return self._finalize_state(state)

    @staticmethod
    def _finalize_state(state: BatchState) -> BatchState:
        """WGS84 결과에 자동 TM 좌표를 보강한다.

        주소·좌표·캐시·보조 API 등 어떤 검색 경로를 거쳐도 화면/CSV의 좌표 형식을
        동일하게 유지하는 최종 경계다.
        """
        for result in state.results:
            enrich_search_result_tm(result)
        return state

    def _clone_cached_state(self, key: str, value: str, row_id: int, representative_row_id: int) -> BatchState:
        base = deepcopy(self.cache[key])
        base.row_id = row_id
        base.original_input = value
        base.duplicate_status = "중복주소_대표결과재사용"
        base.representative_row_id = str(representative_row_id)
        base.memo = (base.memo + " | " if base.memo else "") + f"중복주소 병합 처리: 대표행 {representative_row_id}번 결과 재사용"
        enrich_search_result_tm(base)

        logs: List[ApiLog] = [ApiLog(row_id, "중복 캐시 재사용", "LOCAL_CACHE", value, "CACHE_HIT", 1, base.matched_address, f"대표행 {representative_row_id}")]
        candidates = []
        for cand in deepcopy(self.cache_candidates.get(key, [])):
            cand.row_id = row_id
            cand.original_input = value
            candidates.append(cand)

        provider_candidates = []
        for pcand in deepcopy(self.cache_provider_candidates.get(key, [])):
            pcand.row_id = row_id
            pcand.original_input = value
            provider_candidates.append(pcand)

        return BatchState(results=[base], api_logs=logs, candidates=candidates, provider_candidates=provider_candidates)

    def _apply_public_data_validation(self, address: str, row_id: int, result: SearchResult, state: BatchState) -> None:
        """공공데이터 법정동코드 검증 결과를 선택적으로 추가한다.

        기본 비활성화(validate_legal_dong=False). VWorld가 이미 성공한 결과에
        추가 API 왕복을 매 건 발생시켜 배치 속도를 크게 저하시키기 때문이다.
        """
        if not self.validate_legal_dong:
            return
        if not self.multi_provider_mode or not self.multi_provider.public_data_key:
            if self.multi_provider_mode:
                state.api_logs.append(ApiLog(row_id, "공공데이터 법정동 검증", "PUBLIC_DATA", address, "NO_KEY", 0, "", "키 없음으로 건너뜀"))
            return
        validation, code, validity, logs = self.multi_provider.public_data.validate_address(address, row_id=row_id)
        state.api_logs.extend(logs)
        result.public_data_validation = validation
        result.legal_dong_code = code
        result.legal_dong_validity = validity

    def _multi_provider_fallback(self, query: str, row_id: int, state: BatchState, trigger_stage: str) -> Optional[SearchResult]:
        if not self.multi_provider_mode or not self.multi_provider.has_any_provider():
            return None
        mp_result, provider_candidates, logs = self.multi_provider.resolve_address(query, row_id=row_id)
        state.api_logs.extend(logs)
        state.provider_candidates.extend(provider_candidates)
        if mp_result:
            mp_result.method = f"{trigger_stage} → {mp_result.method}"
            return mp_result
        return None

    def _search_profile(self, query: str) -> str:
        if self.search_preference == "place":
            return "place"
        if self.search_preference == "address":
            return "address"
        return "place" if is_likely_poi_query(query) else "address"

    def search_address(self, address: str, row_id: int) -> BatchState:
        normalized = normalize_address_text(address)
        profile = self._search_profile(normalized)
        # 검색전략/후보선정 로직 변경 시 과거 실패 캐시가 새 기능을 가로막지 않도록
        # 버전이 포함된 키를 사용한다.
        cache_key = f"ADDR161::{profile}::" + build_search_key(normalized)
        if cache_key not in self.cache:
            self._hydrate_from_persistent_cache(cache_key)
        if cache_key in self.cache:
            representative = int(self.cache[cache_key].representative_row_id or self.cache[cache_key].row_id)
            return self._clone_cached_state(cache_key, address, row_id, representative)

        state = BatchState()
        result = SearchResult(row_id=row_id, original_input=address, input_type="주소", representative_row_id=str(row_id))

        # 시설명·고유명사형 입력은 주소 지오코더보다 Kakao 키워드/TMAP POI가 목적에 맞다.
        # 자동 모드에서는 입력을 분류하고, 장소 우선 모드에서는 사용자가 강제로 이 경로를 선택한다.
        if profile == "place" and self.multi_provider_mode and (self.multi_provider.kakao_key or self.multi_provider.tmap_key):
            poi_result, provider_candidates, poi_logs = self.multi_provider.resolve_place_fast(
                normalized, row_id=row_id
            )
            state.api_logs.extend(poi_logs)
            state.provider_candidates.extend(provider_candidates)
            if poi_result:
                poi_result.input_type = "장소/POI"
                poi_result.method = "Kakao/TMAP 장소검색 우선 → " + poi_result.method
                poi_result.memo = ((poi_result.memo + " | ") if poi_result.memo else "") + "고유명사·시설명 입력으로 판정되어 장소검색 엔진을 우선 사용"
                state.results.append(poi_result)
                self._save_cache(cache_key, poi_result, state)
                return state
            result.status = "실패_장소검색결과없음" if not provider_candidates else "미처리_장소후보검토필요"
            result.input_type = "장소/POI"
            result.method = "Kakao/TMAP POI 병렬검색"
            result.point_name = normalized
            result.memo = (
                "장소검색 공급자에서 확정 가능한 후보를 찾지 못했습니다. "
                "일반 주소라면 검색방식을 '주소 우선'으로 바꿔 다시 검색하세요."
            )
            result.candidate_count = len(provider_candidates)
            state.results.append(result)
            state.api_logs.append(ApiLog(
                row_id, "장소검색 우선", "MULTI_PROVIDER", normalized, result.status,
                len(provider_candidates), "", "주소 지오코더 장시간 fallback을 생략"
            ))
            return state

        # 1차 주소검색: VWorld 현행주소. VWorld 키가 없어도 Kakao/TMAP 보조 엔진이 있으면 fallback을 시도한다.
        if not self.vworld.api_key:
            mp_result = self._multi_provider_fallback(normalized, row_id, state, "VWorld키없음")
            if mp_result:
                state.results.append(mp_result)
                self._save_cache(cache_key, mp_result, state)
                return state
            result.status = "실패_API키없음"
            result.method = "VWorld"
            result.memo = "VWorld API 키가 없어 주소→좌표 변환을 수행할 수 없습니다. Kakao/TMAP 보조키도 없거나 자동확정 기준을 충족하지 못했습니다."
            state.results.append(result)
            self._save_cache(cache_key, result, state)
            return state

        v_result, logs = self.vworld.search_address(normalized, row_id=row_id)
        state.api_logs.extend(logs)
        if v_result:
            point = v_result.get("point", {}) or {}
            result.status = "성공_VWorld_현행주소"
            result.method = "VWorld"
            result.matched_address = v_result.get("text", normalized) or normalized
            matched_text = str(v_result.get("text", "") or "").strip()
            # VWorld 응답이 도로명인지 지번인지 별도 필드를 주지 않는 변형을 대비해
            # 도로 접미사+건물번호 패턴을 분리한다. 도로명 번호를 건축HUB 본번으로 오인하지 않는다.
            if re.search(r"[가-힣0-9](대로|로|길)\s*\d", matched_text):
                result.road_address = matched_text
                result.jibun_address = ""
            else:
                result.jibun_address = matched_text
            result.x = str(point.get("x", ""))
            result.y = str(point.get("y", ""))
            result.crs = "WGS84"
            result.candidate_count = 1
            result.memo = "VWorld 현행주소 검색 성공"
            result.representative_provider = "VWorld"
            result.provider_summary = "VWorld"
            result.confidence_score = "기준엔진성공"
            self._apply_public_data_validation(result.matched_address or normalized, row_id, result, state)
            state.results.append(result)
            self._save_cache(cache_key, result, state)
            return state

        # 2차: JUSO hstryYn=Y 변동주소 검색
        if not self.juso.api_key:
            mp_result = self._multi_provider_fallback(normalized, row_id, state, "VWorld실패_JUSO키없음")
            if mp_result:
                state.results.append(mp_result)
                self._save_cache(cache_key, mp_result, state)
                return state
            result.status = "실패_API키없음"
            result.method = "VWorld → JUSO_hstryYn_Y"
            result.memo = "VWorld 1차 실패 후 도로명주소 API 키가 없어 변동주소 검색 불가"
            if self._historical_fallback(address, row_id, result, state, "JUSO_API_KEY_MISSING"):
                self._save_cache(cache_key, state.results[-1], state)
                return state
            state.results.append(result)
            self._save_cache(cache_key, result, state)
            return state

        candidates, juso_logs = self.juso.search_changed_address(normalized, row_id=row_id)
        state.api_logs.extend(juso_logs)
        result.candidate_count = len(candidates)
        state.candidates.extend(candidates)

        if not candidates:
            mp_result = self._multi_provider_fallback(normalized, row_id, state, "VWorld_JUSO후보없음")
            if mp_result:
                state.results.append(mp_result)
                self._save_cache(cache_key, mp_result, state)
                return state
            result.status = "실패_도로명주소_후보없음"
            result.method = "VWorld → JUSO_hstryYn_Y"
            result.memo = "VWorld 1차 검색 실패, 도로명주소 API hstryYn=Y 후보 없음"
            if self._historical_fallback(address, row_id, result, state, "JUSO_NO_CANDIDATES"):
                self._save_cache(cache_key, state.results[-1], state)
                return state
            state.results.append(result)
            self._save_cache(cache_key, result, state)
            return state

        selected, candidates = self.select_best_candidate(normalized, candidates)
        state.candidates = [c for c in state.candidates if c.row_id != row_id] + candidates

        if not selected:
            mp_result = self._multi_provider_fallback(normalized, row_id, state, "VWorld_JUSO후보불명확")
            if mp_result:
                state.results.append(mp_result)
                self._save_cache(cache_key, mp_result, state)
                return state
            result.status = "실패_도로명주소_후보다수_자동확정불가"
            result.method = "VWorld → JUSO_hstryYn_Y"
            result.memo = f"도로명주소 API 후보 {len(candidates)}건 반환, 구조 일치 근거 부족으로 자동 확정하지 않음"
            if self._historical_fallback(address, row_id, result, state, "JUSO_MULTIPLE_OR_UNCLEAR"):
                self._save_cache(cache_key, state.results[-1], state)
                return state
            state.results.append(result)
            self._save_cache(cache_key, result, state)
            return state

        # 3차: 선택 후보의 현행주소를 VWorld로 좌표 변환
        selected_addr = selected.jibun_addr or selected.road_addr
        state.api_logs.append(ApiLog(
            row_id=row_id,
            step="JUSO 후보 선택",
            api_name="LOCAL_SELECTOR",
            request_summary=normalized,
            response_status="SELECTED",
            result_count=len(candidates),
            selected_candidate=selected_addr,
            memo="구조 기반 후보 자동 확정",
        ))
        v2_result, v2_logs = self.vworld.search_address(selected_addr, row_id=row_id)
        state.api_logs.extend(v2_logs)
        if v2_result:
            point = v2_result.get("point", {}) or {}
            result.status = "성공_도로명주소_변동주소_VWorld"
            result.method = "VWorld → JUSO_hstryYn_Y → VWorld"
            result.matched_address = v2_result.get("text", selected_addr) or selected_addr
            result.road_address = selected.road_addr
            result.jibun_address = selected.jibun_addr
            result.x = str(point.get("x", ""))
            result.y = str(point.get("y", ""))
            result.crs = "WGS84"
            result.memo = "VWorld 1차 실패 후 도로명주소 변동주소 후보를 현행주소로 변환하여 좌표 검색 성공"
            result.representative_provider = "VWorld"
            result.provider_summary = "VWorld, JUSO"
            result.confidence_score = "JUSO변동주소+VWorld성공"
            self._apply_public_data_validation(selected_addr, row_id, result, state)
            state.results.append(result)
            self._save_cache(cache_key, result, state)
            return state

        mp_result = self._multi_provider_fallback(selected_addr, row_id, state, "JUSO후보_VWorld2차실패")
        if mp_result:
            state.results.append(mp_result)
            self._save_cache(cache_key, mp_result, state)
            return state

        result.status = "실패_VWorld_2차좌표변환실패"
        result.method = "VWorld → JUSO_hstryYn_Y → VWorld"
        result.road_address = selected.road_addr
        result.jibun_address = selected.jibun_addr
        result.matched_address = selected_addr
        result.memo = "도로명주소 API 후보는 확보했으나 VWorld 2차 좌표 변환 실패"
        if self._historical_fallback(address, row_id, result, state, "VWORLD_SECOND_FAIL"):
            self._save_cache(cache_key, state.results[-1], state)
            return state
        state.results.append(result)
        self._save_cache(cache_key, result, state)
        return state

    def _apply_historical_metadata(self, result: SearchResult, metadata: Dict[str, str]) -> None:
        result.old_address_judgement = metadata.get("old_address_judgement", "")
        result.admin_history = metadata.get("admin_history", "")
        result.abolished_legal_dong = metadata.get("abolished_legal_dong", "")
        result.current_candidate_count = metadata.get("current_candidate_count", "")
        result.parcel_history_review_required = metadata.get("parcel_history_review_required", "")
        result.auto_confirmable = metadata.get("auto_confirmable", "")
        result.evidence_source = metadata.get("evidence_source", "")
        result.manual_review_reason = metadata.get("manual_review_reason", "")

    def _historical_fallback(self, address: str, row_id: int, result: SearchResult, state: BatchState, trigger_stage: str) -> bool:
        """30년 이상 구주소 추적 모드 후속 처리.

        반환값 True는 이 메서드가 최종 결과를 state.results에 추가했음을 의미한다.
        """
        if not self.historical_mode or self.historical_resolver is None:
            return False

        generated_addresses, trace_rows, legal_rows, parcel_rows, metadata = self.historical_resolver.analyze(address, row_id)
        state.historical_trace_rows.extend(trace_rows)
        state.legal_dong_rows.extend(legal_rows)
        state.parcel_review_rows.extend(parcel_rows)
        self._apply_historical_metadata(result, metadata)

        state.api_logs.append(ApiLog(
            row_id=row_id,
            step="30년 이상 구주소 추적 모드 시작",
            api_name="HISTORICAL_RESOLVER",
            request_summary=address,
            response_status="START",
            result_count=len(generated_addresses),
            selected_candidate="",
            memo=f"트리거={trigger_stage}; 행정구역 이력 후보 {len(generated_addresses)}건; 법정동 단서 {len(legal_rows)}건",
        ))

        # 1) 도로명주소 API 키워드 확장 검색. 기존 full keyword 실패 후에도 리+지번 등으로 재확인한다.
        all_candidates: List[CandidateAddress] = []
        if self.juso.api_key:
            for keyword in self.historical_resolver.keyword_variants(address):
                cands, logs = self.juso.search_changed_address(keyword, row_id=row_id)
                state.api_logs.extend(logs)
                if cands:
                    state.historical_trace_rows.append([
                        row_id,
                        address,
                        "도로명주소API 키워드확장",
                        ", ".join(f"{k}={v}" for k, v in extract_structural_tokens(address).items() if v),
                        keyword,
                        "JUSO hstryYn=Y",
                        "",
                        "변동주소 검색",
                        "API응답",
                        "후보검증필요",
                        "후보 다수 가능성 있음",
                        f"후보 {len(cands)}건 반환",
                    ])
                    all_candidates.extend(cands)
        # 기존 후보주소와 중복되지 않게 병합
        seen_cand = set((c.road_addr, c.jibun_addr) for c in state.candidates)
        for cand in all_candidates:
            key = (cand.road_addr, cand.jibun_addr)
            if key not in seen_cand:
                state.candidates.append(cand)
                seen_cand.add(key)

        selected: Optional[CandidateAddress] = None
        merged_candidates = [c for c in state.candidates if c.row_id == row_id]
        if merged_candidates:
            selected, merged_candidates = self.select_best_candidate(address, merged_candidates)
            state.candidates = [c for c in state.candidates if c.row_id != row_id] + merged_candidates
            result.candidate_count = max(result.candidate_count, len(merged_candidates))
            result.current_candidate_count = str(max(len(generated_addresses), len(merged_candidates)))

        if selected:
            selected_addr = selected.jibun_addr or selected.road_addr
            state.api_logs.append(ApiLog(
                row_id=row_id,
                step="30년 구주소 JUSO 후보 선택",
                api_name="HISTORICAL_SELECTOR",
                request_summary=address,
                response_status="SELECTED",
                result_count=len(merged_candidates),
                selected_candidate=selected_addr,
                memo="구조 기반 후보 자동 확정 후 VWorld 좌표 변환 시도",
            ))
            v_result, v_logs = self.vworld.search_address(selected_addr, row_id=row_id)
            state.api_logs.extend(v_logs)
            if v_result:
                point = v_result.get("point", {}) or {}
                result.status = "성공_30년구주소_JUSO변동주소_VWorld"
                result.method = "30년구주소추적 → JUSO_hstryYn_Y_키워드확장 → VWorld"
                result.matched_address = v_result.get("text", selected_addr) or selected_addr
                result.road_address = selected.road_addr
                result.jibun_address = selected.jibun_addr
                result.x = str(point.get("x", ""))
                result.y = str(point.get("y", ""))
                result.crs = "WGS84"
                result.auto_confirmable = "예"
                result.representative_provider = "VWorld"
                result.provider_summary = "VWorld, JUSO, HISTORICAL"
                result.memo = "30년 이상 구주소 추적 모드에서 도로명주소 변동주소 후보를 현행주소로 변환하여 좌표 검색 성공"
                self._apply_public_data_validation(selected_addr, row_id, result, state)
                state.results.append(result)
                return True

        # 2) 행정구역 변경이력 파일에서 생성된 현행 후보주소를 VWorld로 직접 검증한다.
        successful_admin_results: List[Tuple[str, Dict[str, Any]]] = []
        for candidate_addr in generated_addresses:
            v_result, v_logs = self.vworld.search_address(candidate_addr, row_id=row_id)
            state.api_logs.extend(v_logs)
            if v_result:
                successful_admin_results.append((candidate_addr, v_result))

        if len(successful_admin_results) == 1:
            candidate_addr, v_result = successful_admin_results[0]
            point = v_result.get("point", {}) or {}
            result.status = "성공_30년구주소_행정구역이력_VWorld"
            result.method = "30년구주소추적 → 행정구역변경이력 → VWorld"
            result.matched_address = v_result.get("text", candidate_addr) or candidate_addr
            result.jibun_address = result.matched_address
            result.x = str(point.get("x", ""))
            result.y = str(point.get("y", ""))
            result.crs = "WGS84"
            result.candidate_count = len(generated_addresses)
            result.current_candidate_count = str(len(generated_addresses))
            result.auto_confirmable = "예"
            result.representative_provider = "VWorld"
            result.provider_summary = "VWorld, HISTORICAL"
            result.memo = "행정구역 변경이력 파일에서 생성된 후보 1건이 VWorld 좌표 변환에 성공"
            self._apply_public_data_validation(candidate_addr, row_id, result, state)
            state.results.append(result)
            return True

        if len(successful_admin_results) > 1:
            result.status = "실패_30년구주소_후보다수_수동검토필요"
            result.method = "30년구주소추적 → 행정구역변경이력 → VWorld"
            result.candidate_count = len(successful_admin_results)
            result.current_candidate_count = str(len(successful_admin_results))
            result.auto_confirmable = "아니오"
            result.manual_review_reason = "행정구역 이력 후보 중 VWorld 변환 성공 후보가 여러 건 있어 자동 확정 금지"
            result.memo = result.manual_review_reason
            state.results.append(result)
            return True

        # 3) Kakao/TMAP fallback은 구주소 모드에서도 마지막에 한 번 더 시도한다.
        mp_result = self._multi_provider_fallback(address, row_id, state, "30년구주소추적_최종보조")
        if mp_result:
            mp_result.old_address_judgement = result.old_address_judgement
            mp_result.admin_history = result.admin_history
            mp_result.abolished_legal_dong = result.abolished_legal_dong
            mp_result.parcel_history_review_required = result.parcel_history_review_required
            state.results.append(mp_result)
            return True

        # 4) 자동 확정 실패: 후보와 근거를 남기고 수동검토 대상으로 분류한다.
        result.status = "실패_30년구주소_수동검토필요"
        result.method = "30년구주소추적"
        result.candidate_count = max(result.candidate_count, len(generated_addresses), len(merged_candidates))
        result.current_candidate_count = str(result.candidate_count)
        result.auto_confirmable = "아니오"
        if not result.manual_review_reason:
            if legal_rows:
                result.manual_review_reason = "폐지/현존 법정동 단서는 있으나 현행 지번 1건으로 자동 연결할 근거 부족"
            elif generated_addresses:
                result.manual_review_reason = "행정구역 변경이력 후보는 있으나 VWorld 좌표 변환 실패"
            else:
                result.manual_review_reason = "보조자료 또는 공공 API에서 현행주소 후보를 확정하지 못함"
        result.memo = result.manual_review_reason + " | 토지대장·폐쇄지적도·연속지적도·토지이동내역·고시도면 확인 필요"
        state.results.append(result)
        return True

    def _is_single_juso_lot_match(self, input_address: str, cand: CandidateAddress) -> bool:
        """JUSO hstryYn=Y 단일 후보 보정 선택 기준."""
        inp = extract_structural_tokens(input_address)
        cand_tokens = extract_structural_tokens(cand.jibun_addr or cand.road_addr)
        has_precise_input = bool(inp.get("emd") and inp.get("li") and inp.get("bun"))
        lot_matches = bool(
            inp.get("li")
            and inp.get("bun")
            and inp.get("li") == cand_tokens.get("li")
            and inp.get("bun") == cand_tokens.get("bun")
            and (not inp.get("ji") or inp.get("ji") == cand_tokens.get("ji"))
        )
        return has_precise_input and lot_matches

    def select_best_candidate(self, input_address: str, candidates: List[CandidateAddress]) -> Tuple[Optional[CandidateAddress], List[CandidateAddress]]:
        scored: List[Tuple[int, int, CandidateAddress]] = []
        for idx, cand in enumerate(candidates):
            score, reason, auto = candidate_score_and_reason(input_address, cand)
            cand.auto_confirmable = auto
            cand.reject_reason = "" if auto else reason
            scored.append((score, idx, cand))

        # 구주소 변동검색 핵심 보정:
        # 입력 읍면동명과 현행 읍면동명이 다르더라도 JUSO hstryYn=Y가 리+지번 일치 단일 후보를 반환하면
        # VWorld 2차 좌표 검증 단계까지 진행한다. 여러 후보일 때는 기존처럼 자동확정 금지한다.
        if len(candidates) == 1 and not candidates[0].auto_confirmable:
            only = candidates[0]
            if self._is_single_juso_lot_match(input_address, only):
                only.auto_confirmable = True
                only.selected = True
                only.reject_reason = ""
                return only, candidates

        auto_candidates = [(s, i, c) for s, i, c in scored if c.auto_confirmable]
        auto_candidates.sort(key=lambda x: (-x[0], x[1]))

        if len(auto_candidates) == 1:
            selected = auto_candidates[0][2]
            selected.selected = True
            return selected, candidates

        if len(auto_candidates) > 1:
            top_score = auto_candidates[0][0]
            top = [x for x in auto_candidates if x[0] == top_score]
            if len(top) == 1:
                selected = top[0][2]
                selected.selected = True
                for _, _, cand in auto_candidates[1:]:
                    cand.reject_reason = cand.reject_reason or "상위 후보 아님"
                return selected, candidates
            for _, _, cand in auto_candidates:
                cand.reject_reason = "동점 자동확정 후보가 여러 건 있어 자동확정 금지"
            return None, candidates

        return None, candidates

    def search_coordinate(self, coord_text: str, row_id: int) -> BatchState:
        state = BatchState()
        parsed = parse_coordinate_pair(coord_text)
        result = SearchResult(row_id=row_id, original_input=coord_text, input_type="좌표", representative_row_id=str(row_id))
        if not parsed:
            result.status = "실패_입력형식오류"
            result.memo = "좌표 쌍을 판독할 수 없습니다."
            state.results.append(result)
            return state

        x, y, crs, memo = parsed
        result.x = str(x)
        result.y = str(y)
        result.crs = crs

        if crs != "WGS84" and not crs.startswith(("UTM-K", "Korea2000", "Korean1985", "KATEC", "EPSG")):
            result.status = "실패_좌표계변환필요"
            result.method = "좌표판독"
            result.memo = memo + " - pyproj 설치 또는 좌표계 힌트(EPSG/UTM-K/TM/Bessel)를 확인하세요."
            state.results.append(result)
            return state

        if not (124 <= x <= 132 and 33 <= y <= 39):
            result.status = "실패_좌표범위오류"
            result.method = "좌표판독"
            result.memo = "대한민국 WGS84 경위도 범위를 벗어났습니다."
            state.results.append(result)
            return state

        reverse = None
        if self.vworld.api_key:
            reverse, logs = self.vworld.reverse_coord(x, y, row_id=row_id)
            state.api_logs.extend(logs)
        else:
            state.api_logs.append(ApiLog(row_id, "VWorld 좌표→주소", "VWorld", f"{x},{y}", "NO_KEY", 0, "", "VWorld API 키 없음"))

        if reverse:
            results = reverse.get("results", [])
            first = results[0] if results else {}
            text = first.get("text", "") or first.get("structure", {}).get("level4L", "")
            result.status = "성공_VWorld_좌표주소변환"
            result.method = "VWorld_reverse"
            result.matched_address = text
            result.memo = memo
            result.representative_provider = "VWorld"
            result.provider_summary = "VWorld"
            state.results.append(result)
            return state

        mp_result, mp_logs = self.multi_provider.reverse_coord(x, y, row_id=row_id)
        state.api_logs.extend(mp_logs)
        if mp_result:
            mp_result.memo = memo + " | VWorld reverse 실패 후 보조 API 사용"
            state.results.append(mp_result)
            return state

        result.status = "실패_VWorld응답없음"
        result.method = "VWorld_reverse"
        result.memo = "좌표→주소 변환 결과 없음"
        state.results.append(result)
        return state

    def _save_cache(self, key: str, result: SearchResult, state: BatchState) -> None:
        enrich_search_result_tm(result)
        self.cache[key] = deepcopy(result)
        self.cache_logs[key] = deepcopy(state.api_logs)
        self.cache_candidates[key] = deepcopy(state.candidates)
        self.cache_provider_candidates[key] = deepcopy(state.provider_candidates)
        # 외부 지도/지오코딩 공급자 응답은 공급자 저장정책을 우선한다.
        # VWorld는 별도 저장을 금지하고 Kakao 지도/로컬은 결과 데이터의 DB화를 제한하며,
        # TMAP은 24시간 초과 사용을 제한하므로 이 영속 주소 캐시에는 저장하지 않는다.
        # 같은 실행 내 중복은 self.cache와 BatchWorker 대표행 재사용으로 계속 제거된다.
        provider_text = " ".join((
            str(result.representative_provider or ""), str(result.provider_summary or ""),
            str(result.method or ""),
        )).upper()
        restricted = any(token in provider_text for token in ("VWORLD", "KAKAO", "TMAP"))
        if (
            self.persistent_cache
            and str(result.status or "").startswith("성공")
            and not restricted
        ):
            self.persistent_cache.set(key, result, state.candidates, state.provider_candidates)

    def _hydrate_from_persistent_cache(self, key: str) -> None:
        if not self.persistent_cache:
            return
        cached = self.persistent_cache.get(key, SearchResult, CandidateAddress, ProviderCandidate)
        if not cached:
            return
        self.cache[key] = cached["result"]
        self.cache_logs[key] = [ApiLog(cached["result"].row_id, "영속 캐시 재사용", "LOCAL_DB_CACHE", key, "CACHE_HIT", 1, cached["result"].matched_address, "이전 실행에서 저장된 성공 결과")]
        self.cache_candidates[key] = cached["candidates"]
        self.cache_provider_candidates[key] = cached["provider_candidates"]

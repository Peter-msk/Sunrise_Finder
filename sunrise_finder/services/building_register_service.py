# -*- coding: utf-8 -*-
"""건축물대장 조회 서비스."""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Sequence

from ..clients.building_register import BuildingRegisterClient, BuildingRegisterQuery
from ..clients.juso import JusoClient
from ..models import BuildingRegister, CandidateAddress, SurveyPoint
from .building_related_parcels import parse_related_parcel_addresses
from .building_register_summaries import summarize_housing_price, summarize_sewage
from .building_hub_freshness import build_operation_completeness, response_fingerprint
from ..utils.text import normalize_address_text


class BuildingRegisterService:
    """조사지점 주소를 건축HUB 조회 파라미터로 변환하고 속성정보를 조회한다."""

    # 하나의 도로명주소에 학교·병원·공동주택처럼 매우 많은 관련지번이
    # 연결될 수 있다. 사용자가 선택한 HUB 업무 수와 곱해져 호출량이 폭증하는
    # 것을 막기 위한 안전 상한이다. 초과분은 결과 메모에 명확히 남긴다.
    MAX_RELATED_PARCELS = 30

    def __init__(self, public_data_key: str = "", juso_key: str = "") -> None:
        self.client = BuildingRegisterClient(public_data_key)
        self.juso = JusoClient(juso_key) if juso_key else None
        self.juso_key = juso_key or ""

    @staticmethod
    def make_placeholder(point: SurveyPoint, status: str, memo: str = "") -> BuildingRegister:
        return BuildingRegister(point_id=point.point_id, input_address=point.address(), status=status, memo=memo)

    def query_by_points(self, points: Iterable[SurveyPoint]) -> List[BuildingRegister]:
        return [self.query_point(point) for point in points]

    @staticmethod
    def estimate_call_budget(point_count: int, operations) -> Dict[str, int]:
        """10종 상세기능의 기본 호출량과 페이지 여유를 계산한다."""
        selected = [str(x) for x in (operations or []) if str(x)]
        points = max(0, int(point_count or 0))
        base = points * len(selected)
        heavy = sum(1 for key in selected if key in BuildingRegisterClient.HEAVY_OPERATIONS)
        recommended = base + (points * heavy)
        return {
            "points": points,
            "operations": len(selected),
            "base_calls": base,
            "recommended_calls": recommended,
            "parallel_points": min(2, points),
            "parallel_operations": min(2, len(selected)),
        }

    @staticmethod
    def _compact_address(value: str) -> str:
        text = re.sub(r"\([^)]*\)", " ", str(value or ""))
        text = normalize_address_text(text.replace(",", " "))
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _identity_token(value: str) -> str:
        """주소 비교용 토큰을 공백·구두점 차이에 영향받지 않게 정규화한다."""
        return re.sub(r"[^0-9A-Za-z가-힣]", "", str(value or "")).lower()

    @classmethod
    def _road_identity(cls, value: str) -> tuple[str, str, str] | None:
        """Return (road-name, main-number, sub-number) for a road address.

        건물번호 뒤에 다른 문자가 남아 있으면 도로명주소로 보지 않는다. 따라서
        ``태평로1가 31`` 같은 법정동 지번이 ``태평로 1``로 잘못 잘리는 것을 막으면서
        ``홍은6길40``처럼 도로명과 건물번호 사이 공백이 없는 입력도 허용한다.
        """
        text = cls._compact_address(value)
        match = re.search(
            r"([가-힣A-Za-z0-9·-]+(?:대로|로|길))\s*(\d+)"
            r"(?:\s*-\s*(\d+))?\s*$",
            text,
        )
        if not match:
            return None
        return (
            cls._identity_token(match.group(1)),
            str(int(match.group(2))),
            str(int(match.group(3) or 0)),
        )

    @classmethod
    def _parcel_identity(cls, value: str) -> tuple[str, str, str, str] | None:
        """Return (emd/li token, mountain flag, main-number, sub-number).

        법정동은 ``동·리``뿐 아니라 ``태평로1가``, ``을지로2가``처럼 ``가``로
        끝나는 명칭도 존재한다. R4.5의 기존 정규식은 이를 누락해 정상 JUSO 후보를
        모두 거부했으므로 ``가``를 정식 지번 토큰으로 포함한다.
        """
        text = cls._compact_address(value)
        match = re.search(
            r"([가-힣0-9·-]+(?:읍|면|동|리|가))\s+(산\s*)?(\d+)"
            r"(?:\s*-\s*(\d+))?(?:\s*번지)?\s*$",
            text,
        )
        if not match:
            return None
        return (
            cls._identity_token(match.group(1)),
            "1" if match.group(2) else "0",
            str(int(match.group(3))),
            str(int(match.group(4) or 0)),
        )

    @classmethod
    def _candidate_parcel_identity(cls, candidate: CandidateAddress) -> tuple[str, str, str, str] | None:
        """JUSO 후보의 지번주소 또는 구조화 필드에서 지번 식별자를 만든다."""
        parsed = cls._parcel_identity(candidate.jibun_addr)
        if parsed is not None:
            return parsed
        token = str(candidate.li_nm or candidate.emd_nm or "").strip()
        main = str(candidate.lnbr_mnnm or "").strip()
        if not token or not main:
            return None
        mountain = "1" if re.search(r"(?:^|\s)산\s*\d", str(candidate.jibun_addr or "")) else "0"
        return (
            cls._identity_token(token),
            mountain,
            cls._normalized_number(main),
            cls._normalized_number(candidate.lnbr_slno or "0"),
        )

    @classmethod
    def _candidate_parcel_key(cls, candidate: CandidateAddress) -> tuple[str, str, str, str, str] | None:
        """서로 같은 건축HUB 지번 후보인지 판정하는 안정 키."""
        parcel = cls._candidate_parcel_identity(candidate)
        adm = str(candidate.adm_cd or "").strip()
        if parcel is None or len(adm) < 10:
            return None
        return adm[:10], parcel[1], parcel[2], parcel[3], parcel[0]

    @classmethod
    def _related_parcel_addresses(cls, candidate: CandidateAddress) -> list[str]:
        return parse_related_parcel_addresses(candidate, cls._parcel_identity)

    @classmethod
    def _candidate_query(cls, candidate: CandidateAddress, address: str, source: str) -> BuildingRegisterQuery | None:
        adm = str(candidate.adm_cd or "").strip()
        plat, parsed_bun, parsed_ji = cls.split_parcel(candidate.jibun_addr or "")
        bun = str(candidate.lnbr_mnnm or parsed_bun or "").strip()
        ji = str(candidate.lnbr_slno or parsed_ji or "0").strip() or "0"
        query = BuildingRegisterQuery(
            sigungu_code=adm[:5],
            bjdong_code=adm[5:10],
            plat_gb_cd=plat or str(getattr(candidate, "mt_yn", "") or "0") or "0",
            bun=bun,
            ji=ji,
            address=address,
            source=source,
            resolved_road_address=str(candidate.road_addr or "").strip(),
            resolved_jibun_address=str(candidate.jibun_addr or "").strip(),
        )
        return query if query.is_ready() else None

    @classmethod
    def _sigungu_tokens(cls, value: str) -> set[str]:
        tokens = set()
        for token in cls._compact_address(value).split():
            if token.endswith(("특별시", "광역시", "특별자치시", "특별자치도")):
                continue
            if token.endswith(("시", "군", "구")):
                tokens.add(token)
        return tokens

    @classmethod
    def _region_compatible(cls, source: str, candidate: str) -> bool:
        expected = cls._sigungu_tokens(source)
        actual = cls._sigungu_tokens(candidate)
        return not expected or not actual or bool(expected & actual)

    @classmethod
    def _select_juso_candidates(cls, address: str, candidates: Sequence[CandidateAddress]) -> list[CandidateAddress]:
        """입력주소와 동일한 JUSO 대지 후보를 안전하게 모두 선택한다.

        안전성은 유지하되 R4.5처럼 정상 주소까지 모두 차단하지 않도록 다음 순서로
        판정한다.

        1. 도로명+건물 본·부번 또는 법정동/리/가+지번 본·부번이 정확히 일치
        2. 시군구가 입력과 호환
        3. 동일 지번으로 중복 반환된 후보는 하나로 취급
        4. 동일한 도로명주소에 여러 지번이 연결되면 모든 고유 지번을 반환

        건축HUB는 도로명주소 문자열을 직접 받지 않고 법정동코드·본번·부번을
        요청변수로 사용한다. 따라서 도로명주소 한 건이 여러 대지로 연결되는 경우
        임의로 첫 지번을 고르는 대신, 정확히 같은 도로명주소에 연결된 모든 대지를
        별도 HUB 조회 대상으로 유지한다.
        """
        road = cls._road_identity(address)
        parcel = cls._parcel_identity(address)
        accepted: list[CandidateAddress] = []

        for candidate in candidates:
            adm = str(candidate.adm_cd or "").strip()
            lot = str(candidate.lnbr_mnnm or "").strip()
            if len(adm) < 10 or not lot:
                continue

            matched = False
            if road is not None:
                candidate_road = cls._road_identity(candidate.road_addr)
                matched = candidate_road == road and cls._region_compatible(address, candidate.road_addr)
            elif parcel is not None:
                candidate_parcel = cls._candidate_parcel_identity(candidate)
                matched = candidate_parcel == parcel and cls._region_compatible(address, candidate.jibun_addr)

            if matched:
                accepted.append(candidate)

        if not accepted:
            return []

        # 동일 도로명주소가 건물명·상세표기 차이로 중복 반환되는 경우가 있다.
        # 건축HUB 조회에 실제로 쓰이는 admCd+지번이 하나라면 첫 완전 후보를 사용한다.
        unique_by_parcel: dict[tuple[str, str, str, str, str], CandidateAddress] = {}
        for candidate in accepted:
            key = cls._candidate_parcel_key(candidate)
            if key is not None:
                unique_by_parcel.setdefault(key, candidate)
        if unique_by_parcel:
            return list(unique_by_parcel.values())

        # 구조화 키를 만들 수 없더라도 완전히 같은 주소 문자열의 중복이면 허용한다.
        normalized_addresses = {
            (
                cls._identity_token(candidate.road_addr),
                cls._identity_token(candidate.jibun_addr),
            )
            for candidate in accepted
        }
        if len(normalized_addresses) == 1:
            return [accepted[0]]

        # 구조화 지번키를 만들지 못한 서로 다른 후보는 오연결 방지를 위해 사용하지 않는다.
        return []

    @classmethod
    def _select_juso_candidate(cls, address: str, candidates: Sequence[CandidateAddress]) -> CandidateAddress | None:
        """기존 단일 후보 호출부와 회귀검사용 호환 래퍼."""
        selected = cls._select_juso_candidates(address, candidates)
        return selected[0] if len(selected) == 1 else None

    @staticmethod
    def _normalized_number(value: Any, default: str = "0") -> str:
        raw = str(value or "").strip()
        if not raw:
            return default
        try:
            return str(int(raw))
        except Exception:
            return raw.lstrip("0") or default

    @classmethod
    def _result_identity_error(cls, query: BuildingRegisterQuery, row: Dict[str, Any]) -> str:
        """Return a safe mismatch description when a HUB row is not the queried parcel."""
        if not row:
            return ""
        comparisons = (
            ("sigunguCd", query.sigungu_code, "시군구코드"),
            ("bjdongCd", query.bjdong_code, "법정동코드"),
            ("platGbCd", query.plat_gb_cd or "0", "대지구분"),
            ("bun", query.normalized_bun(), "본번"),
            ("ji", query.normalized_ji(), "부번"),
        )
        checked = 0
        for key, expected, label in comparisons:
            actual = row.get(key)
            if actual in (None, "") or expected in (None, ""):
                continue
            checked += 1
            if cls._normalized_number(actual) != cls._normalized_number(expected):
                return f"{label} 불일치"
        expected_road = cls._road_identity(query.resolved_road_address or query.address)
        returned_road = cls._road_identity(str(row.get("roadPlatPlc") or ""))
        if expected_road and returned_road and expected_road != returned_road:
            return "도로명주소 불일치"
        expected_parcel = cls._parcel_identity(query.resolved_jibun_address)
        returned_parcel = cls._parcel_identity(str(row.get("platPlc") or ""))
        if expected_parcel and returned_parcel and expected_parcel != returned_parcel:
            return "지번주소 불일치"
        return ""

    def query_point(self, point: SurveyPoint, *, operations=None, cancel_callback=None, progress_callback=None, operation_workers: int = 2) -> BuildingRegister:
        queries, query_memo = self.resolve_queries(point)
        placeholder_query = queries[0] if queries else self._base_query(point)
        if not self.client.is_enabled():
            return self._empty_from_query(
                point,
                placeholder_query,
                "API키없음",
                "PUBLIC_DATA_API_KEY가 없어 건축물대장 API 호출을 건너뜁니다. 공공데이터포털에서 건축HUB 활용신청 후 일반 인증키(Decoding)를 입력하세요.",
            )
        if not queries:
            return self._empty_from_query(
                point,
                placeholder_query,
                "주소파라미터미확인",
                query_memo or "시군구코드·법정동코드·본번·부번을 확인하지 못했습니다. JUSO_API_KEY와 정확한 지번주소가 필요합니다.",
            )
        selected_labels = [
            self.client.OPERATION_LABELS[key]
            for key in (self.client.DEFAULT_OPERATIONS if operations is None else operations)
            if key in self.client.OPERATION_LABELS
        ]
        operation_memo = f"건축HUB 실제 조회항목: {', '.join(selected_labels)}" if selected_labels else "건축HUB 실제 조회항목 없음"
        parcel_rows: list[tuple[BuildingRegisterQuery, BuildingRegister]] = []

        def make_parcel_progress(parcel_index: int):
            if not progress_callback:
                return None

            def report(done: int, total: int, label: str) -> None:
                overall_total = max(1, len(queries) * max(1, total))
                overall_done = ((parcel_index - 1) * max(1, total)) + done
                progress_callback(
                    overall_done,
                    overall_total,
                    f"대지 {parcel_index}/{len(queries)} · {label}",
                )

            return report

        for index, query in enumerate(queries, start=1):
            if cancel_callback and cancel_callback():
                break
            parcel_progress = make_parcel_progress(index)
            payload = self.client.fetch_all(
                query,
                operations=operations,
                cancel_callback=cancel_callback,
                progress_callback=parcel_progress,
                max_workers=operation_workers,
            )
            parcel_note = f"연결 대지 {index}/{len(queries)}: {query.resolved_jibun_address or query.label()}"
            full_memo = " | ".join(x for x in (query_memo, parcel_note, operation_memo) if x)
            parcel_rows.append((query, self.build_register(
                point, query, payload, full_memo, requested_operations=operations,
            )))

        if not parcel_rows:
            return self._empty_from_query(point, placeholder_query, "사용자중지", "건축HUB 조회가 시작되기 전에 중지되었습니다.")
        if len(parcel_rows) == 1:
            return parcel_rows[0][1]
        return self._merge_parcel_registers(
            point, parcel_rows, query_memo, operation_memo, requested_operations=operations,
        )

    @staticmethod
    def _base_query(point: SurveyPoint) -> BuildingRegisterQuery:
        address = str(point.road_address or point.original_input or point.jibun_address or "").strip()
        return BuildingRegisterQuery(
            sigungu_code=str(getattr(point, "sigungu_code", "") or "").strip(),
            bjdong_code=str(getattr(point, "bjdong_code", "") or "").strip(),
            plat_gb_cd=str(getattr(point, "plat_gb_cd", "") or "").strip(),
            bun=str(getattr(point, "bun", "") or "").strip(),
            ji=str(getattr(point, "ji", "") or "").strip(),
            address=address,
            source="SurveyPoint",
            resolved_road_address=str(getattr(point, "road_address", "") or "").strip(),
            resolved_jibun_address=str(getattr(point, "jibun_address", "") or "").strip(),
        )

    def resolve_queries(self, point: SurveyPoint) -> tuple[list[BuildingRegisterQuery], str]:
        """SurveyPoint에서 건축HUB 조회용 대지 파라미터 목록을 만든다.

        도로명주소의 건물번호를 지번 본번으로 잘못 사용하는 오류를 피하기 위해
        명시적으로 저장된 대장 파라미터 → JUSO 현행주소 → JUSO 변동주소 →
        확실한 지번주소 파싱 순서로 처리한다.
        """
        # Prefer the user-facing road address. Old project files may contain a
        # HUB-returned jibun that was attached by an earlier ambiguous candidate.
        q = self._base_query(point)
        address = q.address

        # 지번 기반으로 확인된 저장 파라미터는 재사용할 수 있다. 다만 도로명주소가
        # 있고 JUSO 연결이 가능한 경우에는 이전 빌드의 오연결 코드를 신뢰하지 않고
        # 도로명+건물번호를 다시 엄격하게 검증한다.
        road_input = self._road_identity(address)
        if q.is_ready() and not (road_input and self.juso is not None):
            q.plat_gb_cd = q.plat_gb_cd or "0"
            q.ji = q.ji or "0"
            return [q], "SurveyPoint에 저장된 건축물대장 조회 파라미터 사용"

        # 도로명주소/장소명은 반드시 JUSO가 반환한 admCd와 지번을 사용한다.
        if self.juso is not None and address:
            all_logs = []
            for historical in (False, True):
                candidates, logs = self.juso.search_address(
                    address,
                    row_id=point.point_id,
                    historical=historical,
                )
                all_logs.extend(logs)
                matched = self._select_juso_candidates(address, candidates)
                if matched:
                    queries: list[BuildingRegisterQuery] = []
                    query_keys: set[tuple[str, str, str, str, str]] = set()
                    related_addresses: list[str] = []
                    for cand in matched:
                        candidate_query = self._candidate_query(
                            cand, address,
                            "JUSO current exact" if not historical else "JUSO history exact",
                        )
                        if candidate_query is not None:
                            key = (
                                candidate_query.sigungu_code, candidate_query.bjdong_code,
                                candidate_query.plat_gb_cd or "0",
                                candidate_query.normalized_bun(), candidate_query.normalized_ji(),
                            )
                            if key not in query_keys:
                                queries.append(candidate_query)
                                query_keys.add(key)
                        related_addresses.extend(self._related_parcel_addresses(cand))

                    # addInfoYn=Y의 relJibun은 한 도로명주소에 연결된 추가 대지를
                    # 제공한다. 같은 법정동은 기존 admCd를 재사용하고, 다른 법정동은
                    # 해당 지번을 JUSO로 한 번 더 확인해 정확한 법정동코드를 얻는다.
                    capped_related = related_addresses[: self.MAX_RELATED_PARCELS]
                    for related_address in capped_related:
                        identity = self._parcel_identity(related_address)
                        related_candidate = None
                        if identity is not None:
                            for cand in matched:
                                primary_identity = self._candidate_parcel_identity(cand)
                                if primary_identity and primary_identity[0] == identity[0]:
                                    related_candidate = CandidateAddress(
                                        row_id=point.point_id, original_input=address, candidate_no=0,
                                        road_addr=str(cand.road_addr or ""), jibun_addr=related_address,
                                        adm_cd=str(cand.adm_cd or ""), emd_nm=str(cand.emd_nm or ""),
                                        li_nm=str(cand.li_nm or ""), lnbr_mnnm=identity[2],
                                        lnbr_slno=identity[3], mt_yn=identity[1],
                                        si_nm=str(getattr(cand, "si_nm", "") or ""),
                                        sgg_nm=str(getattr(cand, "sgg_nm", "") or ""),
                                    )
                                    break
                        if related_candidate is None:
                            related_rows, related_logs = self.juso.search_address(
                                related_address, row_id=point.point_id, historical=False,
                            )
                            all_logs.extend(related_logs)
                            exact_related = self._select_juso_candidates(related_address, related_rows)
                            related_candidate = exact_related[0] if len(exact_related) == 1 else None
                        if related_candidate is None:
                            continue
                        related_query = self._candidate_query(
                            related_candidate, address, "JUSO related parcel exact",
                        )
                        if related_query is None:
                            continue
                        key = (
                            related_query.sigungu_code, related_query.bjdong_code,
                            related_query.plat_gb_cd or "0",
                            related_query.normalized_bun(), related_query.normalized_ji(),
                        )
                        if key not in query_keys:
                            queries.append(related_query)
                            query_keys.add(key)

                    if queries:
                        parcel_text = ", ".join(qry.resolved_jibun_address for qry in queries[:5])
                        suffix = f" 외 {len(queries)-5}필지" if len(queries) > 5 else ""
                        cap_note = (
                            f" · 관련지번 {len(related_addresses)}필지 중 안전상한 "
                            f"{self.MAX_RELATED_PARCELS}필지 적용"
                            if len(related_addresses) > self.MAX_RELATED_PARCELS else ""
                        )
                        return queries, (
                            f"JUSO {'현행' if not historical else '변동'} 도로명주소 정확 일치 · "
                            f"연결 대지 {len(queries)}필지 조회: {parcel_text}{suffix}{cap_note}"
                        )
                if candidates:
                    all_logs.append(type("SelectionLog", (), {
                        "response_status": "후보불일치",
                        "memo": f"입력주소와 구조가 같은 후보가 없어 {len(candidates)}건을 사용하지 않음",
                    })())
                # 현행주소 후보가 있었더라도 admCd/지번이 불완전하면 변동주소 검색까지 계속한다.
            if all_logs:
                last = all_logs[-1]
                juso_memo = f"JUSO 조회상태={last.response_status}, {last.memo}"
            else:
                juso_memo = "JUSO 응답 없음"
        else:
            juso_memo = "JUSO_API_KEY 없음"

        # 마지막 보조수단: 법정동코드가 있고 주소가 명백한 지번형일 때만 숫자를 파싱한다.
        # '테헤란로 152' 같은 도로명 건물번호를 bun=152로 오인하지 않는다.
        parcel_source = str(getattr(point, "jibun_address", "") or "").strip()
        if q.sigungu_code and q.bjdong_code and self.looks_like_parcel_address(parcel_source):
            plat, bun, ji = self.split_parcel(parcel_source)
            if bun:
                q.plat_gb_cd = plat
                q.bun = bun
                q.ji = ji
                q.source = "verified parcel text"
                return [q], "법정동코드와 지번주소 문자열 기반 조회 파라미터 사용"

        return [], (
            f"건축HUB 조회 파라미터 생성 실패: {juso_memo}. "
            "도로명주소는 JUSO_API_KEY로 지번·법정동코드를 확인해야 하며, 공공데이터포털 건축HUB 키도 별도로 필요합니다."
        )

    def resolve_query(self, point: SurveyPoint) -> tuple[BuildingRegisterQuery, str]:
        """기존 단일 조회 호출부를 위한 호환 메서드.

        여러 대지가 연결된 도로명주소는 첫 대지만 반환하되 메모에 전체 필지 수를
        남긴다. 실제 건축HUB 조회는 :meth:`resolve_queries`를 사용해 모든 대지를 처리한다.
        """
        queries, memo = self.resolve_queries(point)
        return (queries[0] if queries else self._base_query(point)), memo

    @staticmethod
    def _payload_dict(register: BuildingRegister) -> Dict[str, Any]:
        try:
            value = json.loads(str(register.hub_raw_data_json or "{}"))
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _dedupe_rows_with_parcel(
        rows: Sequence[Dict[str, Any]],
        parcel_label: str,
        merged: Dict[str, Dict[str, Any]],
    ) -> None:
        """여러 지번 조회에서 같은 건축물 행이 중복될 때 한 번만 보존한다."""
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_key = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
            existing = merged.get(raw_key)
            if existing is None:
                copied = dict(row)
                copied["sourceParcel"] = parcel_label
                merged[raw_key] = copied
                continue
            labels = [x.strip() for x in str(existing.get("sourceParcel", "")).split(" / ") if x.strip()]
            if parcel_label and parcel_label not in labels:
                labels.append(parcel_label)
                existing["sourceParcel"] = " / ".join(labels)

    def _merge_parcel_registers(
        self,
        point: SurveyPoint,
        parcel_rows: Sequence[tuple[BuildingRegisterQuery, BuildingRegister]],
        query_memo: str,
        operation_memo: str,
        requested_operations: Sequence[str] | None = None,
    ) -> BuildingRegister:
        """한 도로명주소에 연결된 여러 대지의 HUB 결과를 한 조회결과로 통합한다."""
        merged_payload: Dict[str, Any] = {}
        parcel_meta: list[dict[str, Any]] = []
        warnings: list[str] = []
        requested = list(dict.fromkeys(
            str(key) for key in (
                requested_operations
                if requested_operations is not None
                else [
                    key for _query, register in parcel_rows
                    for key in self._payload_dict(register)
                    if not str(key).startswith("_")
                ]
            ) if str(key) in self.client.OPERATION_ENDPOINTS
        ))
        parcel_payloads = [self._payload_dict(register) for _query, register in parcel_rows]
        completeness = build_operation_completeness(
            parcel_payloads, requested, self.client.OPERATION_LABELS,
        )
        queried_values = [
            str((payload.get("_meta") or {}).get("queried_at") or register.queried_at or "")
            for payload, (_query, register) in zip(parcel_payloads, parcel_rows)
        ]
        queried_at = max((value for value in queried_values if value), default="")
        attempted_count = len(requested) * len(parcel_rows)
        cached_operation_count = sum(
            max(0, int(getattr(register, "cached_operation_count", 0) or 0))
            for _query, register in parcel_rows
        )
        oldest_cache_age_seconds = max(
            [max(0, int(getattr(register, "oldest_cache_age_seconds", 0) or 0))
             for _query, register in parcel_rows] or [0]
        )
        if attempted_count and cached_operation_count >= attempted_count:
            freshness_status = "캐시 사용"
        elif cached_operation_count:
            freshness_status = "실시간+캐시 혼합"
        else:
            freshness_status = "실시간 조회"
        if completeness["incomplete_operations"]:
            freshness_status = "일부 미완료 · " + freshness_status

        for operation in requested:
            label = self.client.OPERATION_LABELS[operation]
            row_map: Dict[str, Dict[str, Any]] = {}
            ok = False
            truncated = False
            statuses: list[str] = []
            messages: list[str] = []
            for query, register in parcel_rows:
                payload = self._payload_dict(register)
                result = payload.get(operation)
                if not isinstance(result, dict):
                    continue
                parcel_label = str(
                    query.resolved_jibun_address
                    or register.plat_plc
                    or query.label()
                ).strip()
                self._dedupe_rows_with_parcel(result.get("items") or [], parcel_label, row_map)
                ok = ok or bool(result.get("ok"))
                truncated = truncated or bool(result.get("truncated"))
                status = str(result.get("status", "") or "").strip()
                message = str(result.get("message", "") or "").strip()
                if status and status not in statuses:
                    statuses.append(status)
                if message and message not in messages:
                    messages.append(message)
            if row_map or statuses or messages:
                items = list(row_map.values())
                merged_payload[operation] = {
                    "label": label,
                    "status": " / ".join(statuses)[:300],
                    "ok": ok,
                    "total_count": len(items),
                    "truncated": truncated,
                    "message": " | ".join(messages)[:800],
                    "endpoint": self.client.OPERATION_ENDPOINTS.get(operation, ""),
                    "items": items,
                }

        for query, register in parcel_rows:
            parcel_meta.append({
                "road_address": query.resolved_road_address,
                "jibun_address": query.resolved_jibun_address,
                "sigungu_code": query.sigungu_code,
                "bjdong_code": query.bjdong_code,
                "plat_gb_cd": query.plat_gb_cd or "0",
                "bun": query.normalized_bun(),
                "ji": query.normalized_ji(),
                "status": register.status,
            })
            if register.status in {"주소불일치", "조회실패", "주소파라미터미확인"}:
                warnings.append(
                    f"{query.resolved_jibun_address or query.label()}: {register.status}"
                )

        merged_payload["_meta"] = {
            "address_guard_version": "R4_5_5_PERFORMANCE_RESULT_FIELDS_V5",
            "record_schema": "R4_5_5_HUB_RESULT",
            "validated": any(row.status in {"조회성공", "조회결과없음"} for _query, row in parcel_rows),
            "multi_parcel": True,
            "parcel_count": len(parcel_rows),
            "parcel_queries": parcel_meta,
            "input_address": point.road_address or point.original_input or point.address(),
            "resolved_road_address": next(
                (query.resolved_road_address for query, _row in parcel_rows if query.resolved_road_address),
                point.road_address,
            ),
            "resolved_jibun_addresses": [
                query.resolved_jibun_address for query, _row in parcel_rows if query.resolved_jibun_address
            ],
            "warnings": warnings,
            "requested_operations": requested,
            "queried_at": queried_at,
            "freshness_status": freshness_status,
            "cached_operation_count": cached_operation_count,
            "oldest_cache_age_seconds": oldest_cache_age_seconds,
            "operation_completeness": completeness,
            "response_fingerprint_algorithm": "sha256-canonical-business-payload-v1",
        }

        items_by_key = {
            key: [row for row in (merged_payload.get(key, {}) or {}).get("items", []) if isinstance(row, dict)]
            for key in self.client.OPERATION_ENDPOINTS
        }
        basis_items = items_by_key["basis"]
        recap_items = items_by_key["recap_title"]
        title_items = items_by_key["title"]
        floor_items = items_by_key["floor"]
        attached_items = items_by_key["attached_jibun"]
        area_items = items_by_key["exclusive_public_area"]
        sewage_items = items_by_key["sewage"]
        price_items = items_by_key["housing_price"]
        exclusive_items = items_by_key["exclusive"]
        region_items = items_by_key["region_zone"]
        base = title_items[0] if title_items else (recap_items[0] if recap_items else (basis_items[0] if basis_items else {}))
        found = any(items_by_key.values())
        any_ok = any(row.status in {"조회성공", "조회결과없음"} for _query, row in parcel_rows)
        overall_status = "조회성공" if found else ("조회결과없음" if any_ok else "조회실패")

        jibuns = [
            str(query.resolved_jibun_address or "").strip()
            for query, _row in parcel_rows
            if str(query.resolved_jibun_address or "").strip()
        ]
        road_address = next(
            (str(query.resolved_road_address or "").strip() for query, _row in parcel_rows if query.resolved_road_address),
            str(point.road_address or "").strip(),
        )
        counts = {key: len(rows) for key, rows in items_by_key.items()}
        status_parts = [
            f"{self.client.OPERATION_LABELS[key]}:{len(rows)}건"
            for key, rows in items_by_key.items()
            if key in merged_payload
        ]
        memo_parts = [
            query_memo,
            f"도로명주소 1건을 연결 대지 {len(parcel_rows)}필지로 조회",
            operation_memo,
        ]
        if warnings:
            memo_parts.append("일부 대지 확인 필요: " + "; ".join(warnings[:5]))
        if completeness["incomplete_operations"]:
            incomplete_labels = [self.client.OPERATION_LABELS[key] for key in completeness["incomplete_operations"]]
            memo_parts.append("재조회 후보 operation: " + ", ".join(incomplete_labels[:5]))

        merged_payload["_meta"]["response_fingerprint"] = response_fingerprint(merged_payload, requested)

        first_query = parcel_rows[0][0]
        return BuildingRegister(
            point_id=point.point_id,
            input_address=str(point.road_address or point.original_input or point.address()),
            sigungu_code=first_query.sigungu_code if len(parcel_rows) == 1 else "",
            bjdong_code=first_query.bjdong_code if len(parcel_rows) == 1 else "",
            plat_gb_cd=first_query.plat_gb_cd if len(parcel_rows) == 1 else "",
            bun=first_query.normalized_bun() if len(parcel_rows) == 1 else "",
            ji=first_query.normalized_ji() if len(parcel_rows) == 1 else "",
            plat_plc=(" / ".join(jibuns[:3]) + (f" 외 {len(jibuns)-3}필지" if len(jibuns) > 3 else "")),
            road_plat_plc=road_address,
            building_name=self._pick(base, "bldNm", "buildingNm", "건물명"),
            main_purpose=self._pick(base, "mainPurpsCdNm", "mainPurpsNm", "주용도코드명", "주용도"),
            etc_purpose=self._pick(base, "etcPurps", "etcPurpose", "기타용도"),
            gross_area=self._pick(base, "totArea", "grossArea", "연면적"),
            ground_floor_count=self._pick(base, "grndFlrCnt", "groundFloorCount", "지상층수"),
            underground_floor_count=self._pick(base, "ugrndFlrCnt", "undergroundFloorCount", "지하층수"),
            approval_date=self._pick(base, "useAprDay", "useApprovalDate", "사용승인일"),
            register_type=self._pick(base, "regstrKindCdNm", "regstrGbCdNm", "대장종류코드명", "대장구분코드명"),
            basis_summary=self._summarize_basis(basis_items),
            floor_summary=self._summarize_floors(floor_items),
            attached_jibun_summary=self._summarize_attached_jibun(attached_items),
            exclusive_public_area_summary=self._summarize_exclusive_area(area_items),
            sewage_treatment_info=self._summarize_sewage(sewage_items),
            housing_price_summary=self._summarize_housing_price(price_items),
            exclusive_summary=self._summarize_exclusive(exclusive_items),
            region_zone_summary=self._summarize_region_zone(region_items),
            basis_count=len(basis_items), recap_title_count=len(recap_items), title_count=len(title_items),
            floor_count=len(floor_items), attached_jibun_count=len(attached_items),
            exclusive_public_area_count=len(area_items), sewage_count=len(sewage_items),
            housing_price_count=len(price_items), exclusive_count=len(exclusive_items),
            region_zone_count=len(region_items),
            operation_counts_json=json.dumps(counts, ensure_ascii=False, separators=(",", ":")),
            hub_raw_data_json=json.dumps(merged_payload, ensure_ascii=False, separators=(",", ":")),
            queried_at=queried_at,
            freshness_status=freshness_status,
            cached_operation_count=cached_operation_count,
            oldest_cache_age_seconds=oldest_cache_age_seconds,
            status=overall_status,
            memo=" | ".join(x for x in memo_parts + status_parts if x)[:4000],
        )

    @staticmethod
    def looks_like_parcel_address(address: str) -> bool:
        text = str(address or "").strip()
        if not text:
            return False
        # 도로명주소에서 흔한 도로 접미사는 제외한다.
        if re.search(r"[가-힣0-9](대로|로|길)\s*\d", text):
            return False
        return bool(re.search(r"(?:읍|면|동|리|가)\s+(?:산\s*)?\d{1,4}(?:-\d{1,4})?\s*$", text))

    @staticmethod
    def split_parcel(address: str) -> tuple[str, str, str]:
        """지번주소 문자열에서 산 여부, 본번, 부번을 추출한다."""
        text = str(address or "")
        matches = list(re.finditer(r"(?:(산)\s*)?(\d{1,4})(?:\s*-\s*(\d{1,4}))?\s*$", text))
        if not matches:
            return "0", "", "0"
        m = matches[-1]
        return ("1" if m.group(1) else "0", m.group(2) or "", m.group(3) or "0")

    def _empty_from_query(self, point: SurveyPoint, query: BuildingRegisterQuery, status: str, memo: str) -> BuildingRegister:
        """Return a current-build failure record without pretending it is legacy data.

        R4.5.1 left ``hub_raw_data_json`` empty for failures that happened before the
        HUB request (missing key, unresolved JUSO parameters, etc.). The result view
        interpreted every empty payload as a pre-R4.5 stored result and displayed the
        misleading message "R4.5 주소검증 이전 결과". Store an explicit schema/phase
        marker so the UI can show the real current failure reason.
        """
        raw_payload = {
            "_meta": {
                "address_guard_version": "R4_5_ADDRESS_GUARD_V3",
                "record_schema": "R4_5_3_CURRENT_RESULT",
                "validated": False,
                "validation_state": "pre_hub_failure",
                "failure_status": str(status or ""),
                "input_address": query.address or point.address(),
                "resolved_road_address": query.resolved_road_address,
                "resolved_jibun_address": query.resolved_jibun_address,
            }
        }
        return BuildingRegister(
            point_id=point.point_id,
            input_address=query.address or point.address(),
            sigungu_code=query.sigungu_code,
            bjdong_code=query.bjdong_code,
            plat_gb_cd=query.plat_gb_cd or "0",
            bun=query.normalized_bun() if query.bun else "",
            ji=query.normalized_ji() if query.ji else "",
            status=status,
            memo=memo,
            hub_raw_data_json=json.dumps(raw_payload, ensure_ascii=False, separators=(",", ":")),
        )

    def build_register(
        self,
        point: SurveyPoint,
        query: BuildingRegisterQuery,
        payload: Dict[str, Dict[str, Any]],
        query_memo: str = "",
        requested_operations: Sequence[str] | None = None,
    ) -> BuildingRegister:
        items_by_key = {key: self._items(payload, key) for key in self.client.OPERATION_ENDPOINTS}
        basis_items = items_by_key["basis"]
        recap_items = items_by_key["recap_title"]
        title_items = items_by_key["title"]
        floor_items = items_by_key["floor"]
        attached_items = items_by_key["attached_jibun"]
        area_items = items_by_key["exclusive_public_area"]
        sewage_items = items_by_key["sewage"]
        price_items = items_by_key["housing_price"]
        exclusive_items = items_by_key["exclusive"]
        region_items = items_by_key["region_zone"]
        base = title_items[0] if title_items else (recap_items[0] if recap_items else (basis_items[0] if basis_items else {}))
        mismatch = self._result_identity_error(query, base)
        if mismatch:
            returned_address = self._pick(base, "roadPlatPlc", "platPlc", "도로명대지위치", "대지위치")
            return BuildingRegister(
                point_id=point.point_id,
                input_address=query.address or point.address(),
                sigungu_code=query.sigungu_code,
                bjdong_code=query.bjdong_code,
                plat_gb_cd=query.plat_gb_cd or "0",
                bun=query.normalized_bun(),
                ji=query.normalized_ji(),
                plat_plc=returned_address,
                road_plat_plc=self._pick(base, "roadPlatPlc", "도로명대지위치"),
                status="주소불일치",
                memo=(
                    f"건축HUB 결과를 차단했습니다. 입력주소={point.address()} | "
                    f"반환주소={returned_address or '확인불가'} | 원인={mismatch}"
                )[:4000],
                hub_raw_data_json="{}",
            )
        status_parts: List[str] = []
        memo_parts = [query_memo] if query_memo else []
        counts: Dict[str, int] = {}
        raw_payload: Dict[str, Any] = {}
        cached_operation_count = 0
        cache_ages: list[int] = []
        requested = list(dict.fromkeys(
            str(key) for key in (
                requested_operations if requested_operations is not None else payload.keys()
            ) if str(key) in self.client.OPERATION_ENDPOINTS
        ))
        normalized_results: Dict[str, Dict[str, Any]] = {}
        for key in requested:
            label = self.client.OPERATION_LABELS[key]
            source_result = payload.get(key)
            if not isinstance(source_result, dict):
                source_result = {
                    "ok": False, "status": "응답미수신", "items": [], "total_count": 0,
                    "message": "요청 operation 응답을 받지 못했습니다.",
                    "result_code": "REQUEST_NOT_RETURNED",
                }
            result = dict(source_result)
            normalized_results[key] = result
            rows = items_by_key.get(key, [])
            counts[key] = len(rows)
            status_parts.append(f"{label}:{result.get('status','')}/{len(rows)}건")
            from_cache = bool(result.get("from_cache"))
            cache_age = max(0, int(result.get("cache_age_seconds", 0) or 0))
            if from_cache:
                cached_operation_count += 1
                cache_ages.append(cache_age)
            raw_payload[key] = {
                "label": label,
                "status": result.get("status", ""),
                "ok": bool(result.get("ok")),
                "requested": True,
                "total_count": int(result.get("total_count", len(rows)) or 0),
                "truncated": bool(result.get("truncated")),
                "message": str(result.get("message", "") or ""),
                "from_cache": from_cache,
                "cache_created_at": result.get("cache_created_at", 0),
                "cache_age_seconds": cache_age,
                "endpoint": self.client.OPERATION_ENDPOINTS.get(key, ""),
                "items": rows,
            }
            if result.get("message") and not rows:
                memo_parts.append(f"{label} {result.get('message')}")
            if result.get("truncated"):
                memo_parts.append(f"{label} 결과가 {result.get('total_count')}건 중 {len(rows)}건까지만 수신됨")
        queried_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        oldest_cache_age_seconds = max(cache_ages or [0])
        completeness = build_operation_completeness(
            [normalized_results], requested, self.client.OPERATION_LABELS,
        )
        attempted_count = len(requested)
        if attempted_count and cached_operation_count == attempted_count:
            freshness_status = "캐시 사용"
        elif cached_operation_count:
            freshness_status = "실시간+캐시 혼합"
        else:
            freshness_status = "실시간 조회"
        if completeness["incomplete_operations"]:
            freshness_status = "일부 미완료 · " + freshness_status
            incomplete_labels = [self.client.OPERATION_LABELS[key] for key in completeness["incomplete_operations"]]
            memo_parts.append("재조회 후보 operation: " + ", ".join(incomplete_labels[:5]))
        raw_payload["_meta"] = {
            "address_guard_version": "R4_5_ADDRESS_GUARD_V3",
            "record_schema": "R4_5_3_CURRENT_RESULT",
            "validated": True,
            "queried_at": queried_at,
            "freshness_status": freshness_status,
            "cached_operation_count": cached_operation_count,
            "oldest_cache_age_seconds": oldest_cache_age_seconds,
            "requested_operations": requested,
            "operation_completeness": completeness,
            "response_fingerprint_algorithm": "sha256-canonical-business-payload-v1",
            "response_fingerprint": response_fingerprint(normalized_results, requested),
            "input_address": query.address or point.address(),
            "resolved_road_address": query.resolved_road_address,
            "resolved_jibun_address": query.resolved_jibun_address,
        }
        found = any(items_by_key.values())
        attempted_results = [normalized_results[key] for key in requested]
        any_request_ok = any(bool(result.get("ok")) for result in attempted_results)
        failed_results = [result for result in attempted_results if not bool(result.get("ok"))]
        if found:
            overall_status = "조회성공"
        elif any_request_ok:
            overall_status = "조회결과없음"
        else:
            overall_status = "조회실패"
            if failed_results:
                first = failed_results[0]
                detail = str(first.get("message") or first.get("status") or "건축HUB 요청 실패")
                memo_parts.insert(0, f"건축HUB 연결 실패: {detail[:600]}")
        return BuildingRegister(
            point_id=point.point_id,
            input_address=query.address or point.address(),
            sigungu_code=query.sigungu_code,
            bjdong_code=query.bjdong_code,
            plat_gb_cd=query.plat_gb_cd or "0",
            bun=query.normalized_bun(),
            ji=query.normalized_ji(),
            plat_plc=self._pick(base, "platPlc", "대지위치"),
            road_plat_plc=self._pick(base, "roadPlatPlc", "도로명대지위치"),
            building_name=self._pick(base, "bldNm", "buildingNm", "건물명"),
            main_purpose=self._pick(base, "mainPurpsCdNm", "mainPurpsNm", "주용도코드명", "주용도"),
            etc_purpose=self._pick(base, "etcPurps", "etcPurpose", "기타용도"),
            gross_area=self._pick(base, "totArea", "grossArea", "연면적"),
            ground_floor_count=self._pick(base, "grndFlrCnt", "groundFloorCount", "지상층수"),
            underground_floor_count=self._pick(base, "ugrndFlrCnt", "undergroundFloorCount", "지하층수"),
            approval_date=self._pick(base, "useAprDay", "useApprovalDate", "사용승인일"),
            register_type=self._pick(base, "regstrKindCdNm", "regstrGbCdNm", "대장종류코드명", "대장구분코드명"),
            basis_summary=self._summarize_basis(basis_items),
            floor_summary=self._summarize_floors(floor_items),
            attached_jibun_summary=self._summarize_attached_jibun(attached_items),
            exclusive_public_area_summary=self._summarize_exclusive_area(area_items),
            sewage_treatment_info=self._summarize_sewage(sewage_items),
            housing_price_summary=self._summarize_housing_price(price_items),
            exclusive_summary=self._summarize_exclusive(exclusive_items),
            region_zone_summary=self._summarize_region_zone(region_items),
            basis_count=len(basis_items), recap_title_count=len(recap_items), title_count=len(title_items),
            floor_count=len(floor_items), attached_jibun_count=len(attached_items),
            exclusive_public_area_count=len(area_items), sewage_count=len(sewage_items),
            housing_price_count=len(price_items), exclusive_count=len(exclusive_items),
            region_zone_count=len(region_items),
            operation_counts_json=json.dumps(counts, ensure_ascii=False, separators=(",", ":")),
            hub_raw_data_json=json.dumps(raw_payload, ensure_ascii=False, separators=(",", ":")),
            queried_at=queried_at,
            freshness_status=freshness_status,
            cached_operation_count=cached_operation_count,
            oldest_cache_age_seconds=oldest_cache_age_seconds,
            status=overall_status,
            memo=" | ".join([x for x in memo_parts + status_parts if x])[:4000],
        )

    @staticmethod
    def _items(payload: Dict[str, Dict[str, Any]], key: str) -> List[Dict[str, Any]]:
        rows = (payload.get(key, {}) or {}).get("items", []) or []
        return [r for r in rows if isinstance(r, dict)]

    @staticmethod
    def _pick(row: Dict[str, Any], *keys: str) -> str:
        for key in keys:
            val = row.get(key)
            if val not in (None, ""):
                return str(val)
        return ""

    def _generic_summary(self, rows: Sequence[Dict[str, Any]], keys: Sequence[str], limit: int = 8) -> str:
        parts: List[str] = []
        for row in rows[:limit]:
            values = [self._pick(row, key) for key in keys]
            label = " / ".join(v for v in values if v)
            if not label:
                label = ", ".join(f"{k}={v}" for k, v in list(row.items())[:5] if v not in (None, ""))
            if label:
                parts.append(label)
        suffix = f" 외 {len(rows)-limit}건" if len(rows) > limit else ""
        return "; ".join(parts) + suffix

    def _summarize_basis(self, rows: Sequence[Dict[str, Any]]) -> str:
        return self._generic_summary(rows, ("regstrGbCdNm", "regstrKindCdNm", "bldNm", "platPlc", "roadPlatPlc"), 5)

    def _summarize_attached_jibun(self, rows: Sequence[Dict[str, Any]]) -> str:
        return self._generic_summary(rows, ("atchPlatPlc", "atchSigunguCd", "atchBjdongCd", "atchBun", "atchJi"), 12)

    def _summarize_exclusive_area(self, rows: Sequence[Dict[str, Any]]) -> str:
        return self._generic_summary(rows, ("dongNm", "hoNm", "exposPubuseGbCdNm", "mainPurpsCdNm", "area"), 12)

    def _summarize_housing_price(self, rows: Sequence[Dict[str, Any]]) -> str:
        return summarize_housing_price(rows, self._pick)

    def _summarize_exclusive(self, rows: Sequence[Dict[str, Any]]) -> str:
        return self._generic_summary(rows, ("dongNm", "flrNoNm", "hoNm", "mainPurpsCdNm", "area"), 12)

    def _summarize_region_zone(self, rows: Sequence[Dict[str, Any]]) -> str:
        return self._generic_summary(rows, ("jijiguGbCdNm", "jijiguCdNm", "reprYn", "etcJijigu"), 12)

    def _summarize_floors(self, rows: Sequence[Dict[str, Any]]) -> str:
        if not rows:
            return ""
        parts: List[str] = []
        for row in rows[:12]:
            flr = self._pick(row, "flrNoNm", "floorNoNm", "층번호명")
            purps = self._pick(row, "mainPurpsCdNm", "etcPurps", "주용도코드명", "기타용도")
            area = self._pick(row, "area", "면적")
            label = " ".join(x for x in [flr, purps, f"{area}㎡" if area else ""] if x)
            if label:
                parts.append(label)
        suffix = f" 외 {len(rows)-12}건" if len(rows) > 12 else ""
        return "; ".join(parts) + suffix

    def _summarize_sewage(self, rows: Sequence[Dict[str, Any]]) -> str:
        return summarize_sewage(rows, self._pick)

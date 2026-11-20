# -*- coding: utf-8 -*-
"""공통 데이터 모델."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List

from .constants import RESULT_COLUMNS, SPATIAL_ANALYSIS_REVIEW_NOTICE


def format_distance_km(value: Any) -> str:
    """사용자 표기용 이동거리: km 기준 소수점 첫째 자리."""
    try:
        meters = float(value or 0)
    except Exception:
        meters = 0.0
    if meters <= 0:
        return "0.0km"
    return f"{meters / 1000.0:.1f}km"


def format_duration_hm(value: Any) -> str:
    """사용자 표기용 이동시간: 00시00분."""
    try:
        seconds = float(value or 0)
    except Exception:
        seconds = 0.0
    total_minutes = max(0, int(round(seconds / 60.0)))
    hours = total_minutes // 60
    minutes = total_minutes % 60
    return f"{hours:02d}시{minutes:02d}분"


def format_money_won(value: Any) -> str:
    """사용자 표기용 통행료: 천단위 콤마 + 원."""
    try:
        amount = int(round(float(value or 0)))
    except Exception:
        amount = 0
    return f"{amount:,}원"


def format_place_count(value: Any) -> str:
    """사용자 표기용 경유지수: 00개소."""
    try:
        count = int(float(value or 0))
    except Exception:
        count = 0
    return f"{count:02d}개소"


@dataclass
class ApiLog:
    row_id: int
    step: str
    api_name: str
    request_summary: str = ""
    response_status: str = ""
    result_count: int = 0
    selected_candidate: str = ""
    memo: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def to_row(self) -> List[Any]:
        return [
            self.created_at,
            self.row_id,
            self.step,
            self.api_name,
            self.request_summary,
            self.response_status,
            self.result_count,
            self.selected_candidate,
            self.memo,
        ]


@dataclass
class CandidateAddress:
    row_id: int
    original_input: str
    candidate_no: int
    road_addr: str = ""
    jibun_addr: str = ""
    adm_cd: str = ""
    rn_mgt_sn: str = ""
    bd_mgt_sn: str = ""
    zip_no: str = ""
    emd_nm: str = ""
    li_nm: str = ""
    lnbr_mnnm: str = ""
    lnbr_slno: str = ""
    rel_jibun: str = ""
    mt_yn: str = ""
    si_nm: str = ""
    sgg_nm: str = ""
    selected: bool = False
    auto_confirmable: bool = False
    reject_reason: str = ""

    def display_address(self) -> str:
        return self.jibun_addr or self.road_addr

    def to_row(self) -> List[Any]:
        return [
            self.row_id,
            self.original_input,
            self.candidate_no,
            self.road_addr,
            self.jibun_addr,
            self.adm_cd,
            self.rn_mgt_sn,
            self.bd_mgt_sn,
            self.zip_no,
            self.emd_nm,
            self.li_nm,
            self.lnbr_mnnm,
            self.lnbr_slno,
            self.rel_jibun,
            self.mt_yn,
            self.si_nm,
            self.sgg_nm,
            "Y" if self.selected else "N",
            "Y" if self.auto_confirmable else "N",
            self.reject_reason,
        ]


@dataclass
class ProviderCandidate:
    row_id: int
    original_input: str
    candidate_no: int
    provider: str
    candidate_type: str = ""
    name: str = ""
    address: str = ""
    road_address: str = ""
    jibun_address: str = ""
    x: str = ""
    y: str = ""
    legal_dong_code: str = ""
    legal_dong_validation: str = ""
    score: int = 0
    selected: bool = False
    reason: str = ""

    def display_address(self) -> str:
        return self.jibun_address or self.road_address or self.address or self.name

    def xy_tuple(self) -> tuple[float, float] | None:
        try:
            if self.x in (None, "") or self.y in (None, ""):
                return None
            return float(self.x), float(self.y)
        except Exception:
            return None

    def to_row(self) -> List[Any]:
        return [
            self.row_id,
            self.original_input,
            self.candidate_no,
            self.provider,
            self.candidate_type,
            self.name,
            self.address,
            self.road_address,
            self.jibun_address,
            self.x,
            self.y,
            self.legal_dong_code,
            self.legal_dong_validation,
            self.score,
            "Y" if self.selected else "N",
            self.reason,
        ]


@dataclass
class SearchResult:
    row_id: int
    original_input: str
    point_name: str = ""
    input_type: str = "주소"
    status: str = ""
    method: str = ""
    matched_address: str = ""
    road_address: str = ""
    jibun_address: str = ""
    x: str = ""
    y: str = ""
    crs: str = "WGS84"
    tm_x: str = ""
    tm_y: str = ""
    tm_zone: str = ""
    tm_crs: str = ""
    candidate_count: int = 0
    duplicate_status: str = ""
    representative_row_id: str = ""
    memo: str = ""
    old_address_judgement: str = ""
    admin_history: str = ""
    abolished_legal_dong: str = ""
    current_candidate_count: str = ""
    parcel_history_review_required: str = ""
    auto_confirmable: str = ""
    evidence_source: str = ""
    manual_review_reason: str = ""
    representative_provider: str = ""
    provider_summary: str = ""
    public_data_validation: str = ""
    legal_dong_code: str = ""
    legal_dong_validity: str = ""
    kakao_result: str = ""
    tmap_result: str = ""
    candidate_distance_m: str = ""
    confidence_score: str = ""
    nearest_road: str = ""

    def to_row(self) -> List[Any]:
        return [
            self.row_id,
            self.point_name,
            self.original_input,
            self.input_type,
            self.status,
            self.method,
            self.matched_address,
            self.road_address,
            self.jibun_address,
            self.x,
            self.y,
            self.crs,
            self.tm_x,
            self.tm_y,
            self.tm_zone,
            self.tm_crs,
            self.candidate_count,
            self.duplicate_status,
            self.representative_row_id,
            self.memo,
            self.old_address_judgement,
            self.admin_history,
            self.abolished_legal_dong,
            self.current_candidate_count,
            self.parcel_history_review_required,
            self.auto_confirmable,
            self.evidence_source,
            self.manual_review_reason,
            self.representative_provider,
            self.provider_summary,
            self.public_data_validation,
            self.legal_dong_code,
            self.legal_dong_validity,
            self.kakao_result,
            self.tmap_result,
            self.candidate_distance_m,
            self.confidence_score,
            self.nearest_road,
        ]

    def to_user_row(self) -> List[Any]:
        """주소·좌표 화면의 8개 핵심 컬럼만 반환한다.

        진단용 상태·메모·후보 근거는 내부 상세 엑셀에 보존하고 기본 화면과 사용자용
        CSV에서는 제외해 주소와 좌표의 판독 폭을 확보한다.
        """
        result_address = self.road_address or self.jibun_address or self.matched_address
        point_name = self.point_name or f"지점 {self.row_id}"
        from .services.coordinate_service import tm_display_label
        return [
            self.row_id,
            point_name,
            result_address,
            self.x,
            self.y,
            self.tm_x,
            self.tm_y,
            tm_display_label(self.tm_zone, self.tm_crs),
        ]

    @classmethod
    def from_row(cls, row: List[Any]) -> "SearchResult":
        data = dict(zip(RESULT_COLUMNS, row))
        def sval(name: str) -> str:
            return str(data.get(name) or "")
        return cls(
            row_id=int(data.get("순번") or 0),
            point_name=sval("지점명"),
            original_input=sval("원본입력"),
            input_type=sval("입력유형"),
            status=sval("검색상태"),
            method=sval("검색방식"),
            matched_address=sval("매칭주소"),
            road_address=sval("도로명주소"),
            jibun_address=sval("지번주소"),
            x=sval("경도(WGS84_X)"),
            y=sval("위도(WGS84_Y)"),
            crs=sval("좌표계"),
            tm_x=sval("TM_X"),
            tm_y=sval("TM_Y"),
            tm_zone=sval("TM_원점"),
            tm_crs=sval("TM_좌표계"),
            candidate_count=int(data.get("후보수") or 0),
            duplicate_status=sval("중복처리"),
            representative_row_id=sval("대표행번호"),
            memo=sval("메모"),
            old_address_judgement=sval("구주소판정"),
            admin_history=sval("행정구역이력"),
            abolished_legal_dong=sval("폐지법정동여부"),
            current_candidate_count=sval("현행후보주소수"),
            parcel_history_review_required=sval("지번이력검토필요"),
            auto_confirmable=sval("자동확정가능여부"),
            evidence_source=sval("근거자료"),
            manual_review_reason=sval("수동검토사유"),
            representative_provider=sval("대표검색엔진"),
            provider_summary=sval("검색엔진목록"),
            public_data_validation=sval("공공데이터검증결과"),
            legal_dong_code=sval("법정동코드"),
            legal_dong_validity=sval("법정동유효여부"),
            kakao_result=sval("Kakao_결과"),
            tmap_result=sval("TMAP_결과"),
            candidate_distance_m=sval("후보좌표간최대거리_m"),
            confidence_score=sval("신뢰도점수"),
            nearest_road=sval("가까운도로정보"),
        )


@dataclass
class BatchState:
    results: List[SearchResult] = field(default_factory=list)
    api_logs: List[ApiLog] = field(default_factory=list)
    candidates: List[CandidateAddress] = field(default_factory=list)
    provider_candidates: List[ProviderCandidate] = field(default_factory=list)
    dedup_rows: List[List[Any]] = field(default_factory=list)
    historical_trace_rows: List[List[Any]] = field(default_factory=list)
    legal_dong_rows: List[List[Any]] = field(default_factory=list)
    parcel_review_rows: List[List[Any]] = field(default_factory=list)

    def extend(self, other: "BatchState") -> None:
        self.results.extend(other.results)
        self.api_logs.extend(other.api_logs)
        self.candidates.extend(other.candidates)
        self.provider_candidates.extend(other.provider_candidates)
        self.dedup_rows.extend(other.dedup_rows)
        self.historical_trace_rows.extend(other.historical_trace_rows)
        self.legal_dong_rows.extend(other.legal_dong_rows)
        self.parcel_review_rows.extend(other.parcel_review_rows)


# ---------------------------------------------------------------------------
# Sunrise Finder 현장조사 통합 모델
# ---------------------------------------------------------------------------
@dataclass
class SurveyPoint:
    """현장조사 대상 지점.

    v6 주소·좌표 검색 결과를 지도·경로·건축물대장 기능에서 공통으로
    재사용하기 위한 통합 지점 모델이다.
    """
    point_id: int
    name: str = ""
    original_input: str = ""
    road_address: str = ""
    jibun_address: str = ""
    x: str = ""
    y: str = ""
    tm_x: str = ""
    tm_y: str = ""
    tm_zone: str = ""
    tm_crs: str = ""
    source_api: str = ""
    confidence_score: str = ""
    review_required: str = ""
    memo: str = ""
    sigungu_code: str = ""
    bjdong_code: str = ""
    plat_gb_cd: str = ""
    bun: str = ""
    ji: str = ""
    source_layer: str = ""
    spatial_relation: str = ""
    source_distance_m: str = ""

    @classmethod
    def from_search_result(cls, result: SearchResult) -> "SurveyPoint":
        # 도로명주소와 지번주소를 분리 보존한다. 과거에는 둘 중 하나를 jibun_address에
        # 강제로 넣어 건축물대장 조회 시 도로명 건물번호를 지번 본번으로 오인할 수 있었다.
        road_address = str(result.road_address or "").strip()
        jibun_address = str(result.jibun_address or "").strip()
        if not road_address and not jibun_address:
            matched = str(result.matched_address or "").strip()
            # 명백한 도로명 접미사가 있으면 road_address로, 그 외에는 지번 후보로 보존한다.
            import re
            if re.search(r"[가-힣0-9](대로|로|길)\s*\d", matched):
                road_address = matched
            else:
                jibun_address = matched
        return cls(
            point_id=result.row_id,
            name=result.point_name or f"지점 {result.row_id}",
            original_input=result.original_input,
            road_address=road_address,
            jibun_address=jibun_address,
            x=result.x,
            y=result.y,
            tm_x=result.tm_x,
            tm_y=result.tm_y,
            tm_zone=result.tm_zone,
            tm_crs=result.tm_crs,
            source_api=result.representative_provider or result.method,
            confidence_score=result.confidence_score,
            review_required="Y" if result.manual_review_reason else "N",
            memo="",
            sigungu_code=(result.legal_dong_code or "")[:5] if len(result.legal_dong_code or "") >= 10 else "",
            bjdong_code=(result.legal_dong_code or "")[5:10] if len(result.legal_dong_code or "") >= 10 else "",
        )

    def address(self) -> str:
        return self.jibun_address or self.road_address or self.original_input

    def to_row(self) -> List[Any]:
        return [
            self.point_id,
            self.name,
            self.original_input,
            self.road_address,
            self.jibun_address,
            self.x,
            self.y,
            self.tm_x,
            self.tm_y,
            self.tm_zone,
            self.tm_crs,
            self.source_api,
            self.source_layer,
            self.spatial_relation,
            self.source_distance_m,
            self.confidence_score,
            self.review_required,
            self.memo,
        ]


@dataclass
class OverlayLayer:
    """사업구간 등 참고용 지리정보 오버레이 레이어(DXF/KML/KMZ/GeoJSON에서 불러옴).

    지도에는 표시 목적으로만 사용하고(경로계산 입력이 아님), 좌표는 항상
    WGS84 경위도로 정규화해서 저장한다. DXF는 CRS 정보가 없어 불러오는
    시점에 사용자가 지정하거나 자동추정한 좌표계로 변환한 결과가 들어간다.
    """
    layer_id: str
    name: str = ""
    source_format: str = ""  # DXF/KML/KMZ/GeoJSON
    source_path: str = ""
    color: str = "#e11d48"
    visible: bool = True
    coordinate_system_used: str = ""  # DXF만 해당(예: EPSG:5186). KML/GeoJSON은 원래 WGS84라 공란.
    feature_count: int = 0
    vertex_count: int = 0
    memo: str = ""
    analysis_role: str = "reference"  # reference/project_boundary/buffer/vworld_result
    source_layer_id: str = ""
    buffer_distance_m: float = 0.0
    features: List[Dict[str, Any]] = field(default_factory=list)  # [{"kind":"polygon|line|point","name":str,"coordinates":[[lon,lat],...]}]

    def to_row(self) -> List[Any]:
        return [
            self.layer_id,
            self.name,
            self.source_format,
            self.color,
            "Y" if self.visible else "N",
            self.coordinate_system_used,
            self.analysis_role,
            self.source_layer_id,
            self.buffer_distance_m,
            self.feature_count,
            self.vertex_count,
            self.memo,
        ]

    def to_map_payload(self) -> Dict[str, Any]:
        return {
            "id": self.layer_id,
            "name": self.name,
            "color": self.color,
            "visible": self.visible,
            "analysis_role": self.analysis_role,
            "source_layer_id": self.source_layer_id,
            "buffer_distance_m": self.buffer_distance_m,
            "features": self.features,
        }


@dataclass
class VWorldLayerSelection:
    code: str
    name: str = ""
    category: str = ""
    visible: bool = True
    analysis_enabled: bool = True
    opacity: float = 0.55
    memo: str = ""

    def to_row(self) -> List[Any]:
        return [self.code, self.name, self.category, "Y" if self.visible else "N",
                "Y" if self.analysis_enabled else "N", f"{self.opacity:.2f}", self.memo]

    def to_map_payload(self) -> Dict[str, Any]:
        return {
            "code": self.code, "name": self.name, "category": self.category,
            "visible": self.visible, "analysis_enabled": self.analysis_enabled,
            "opacity": self.opacity,
        }


@dataclass
class SpatialAnalysisResult:
    result_id: str
    source_layer_id: str = ""
    vworld_layer_code: str = ""
    vworld_layer_name: str = ""
    feature_name: str = ""
    relation: str = ""
    distance_m: float = 0.0
    intersection_area_sqm: float = 0.0
    selected: bool = True
    added_to_points: bool = False
    status: str = "분석완료"
    memo: str = ""
    geometry: Dict[str, Any] = field(default_factory=dict)
    properties: Dict[str, Any] = field(default_factory=dict)

    def to_row(self) -> List[Any]:
        return [
            self.result_id, self.source_layer_id, self.vworld_layer_code,
            self.vworld_layer_name, self.feature_name, self.relation,
            f"{self.distance_m:.1f}", f"{self.intersection_area_sqm:.1f}",
            "Y" if self.added_to_points else "N", self.status, self.memo,
        ]


@dataclass
class SpatialAnalysisProfile:
    """Reviewable analysis inputs and report contract selected for a project."""
    preset_id: str = "unrecorded"
    preset_name: str = "분석조건 미기록"
    source_layer_id: str = ""
    analysis_mode: str = ""
    buffer_distance_m: float = 0.0
    max_features_per_layer: int = 0
    selected_layer_codes: List[str] = field(default_factory=list)
    result_fields: List[str] = field(default_factory=list)
    map_style_codes: Dict[str, str] = field(default_factory=dict)
    map_style_policy: str = ""
    report_format: str = ""
    review_notice: str = SPATIAL_ANALYSIS_REVIEW_NOTICE


@dataclass
class SpatialBaselineSnapshot:
    """공간분석 결과를 이후 재분석과 비교하기 위한 프로젝트 기준본."""
    baseline_id: str
    name: str = ""
    created_at: str = ""
    source_layer_id: str = ""
    analysis_mode: str = ""
    buffer_distance_m: float = 0.0
    layer_codes: List[str] = field(default_factory=list)
    result_ids: List[str] = field(default_factory=list)
    result_count: int = 0
    fingerprint: str = ""

    def to_row(self) -> List[Any]:
        return [
            self.baseline_id, self.name, self.created_at, self.source_layer_id,
            self.analysis_mode, self.buffer_distance_m, ",".join(self.layer_codes),
            self.result_count, self.fingerprint,
        ]


@dataclass
class ProjectBaselineSnapshot:
    """프로젝트 단위 변경 비교를 위한 항목 지문 기준본."""
    baseline_id: str
    name: str = ""
    created_at: str = ""
    category_counts: Dict[str, int] = field(default_factory=dict)
    category_fingerprints: Dict[str, str] = field(default_factory=dict)
    item_fingerprints: Dict[str, Dict[str, str]] = field(default_factory=dict)
    fingerprint: str = ""


@dataclass
class PhotoRecord:
    """현장사진 메타데이터와 지도 표시 위치."""
    photo_id: str
    file_path: str = ""
    file_name: str = ""
    captured_at: str = ""
    longitude: str = ""
    latitude: str = ""
    altitude_m: str = ""
    direction_deg: str = ""
    camera_make: str = ""
    camera_model: str = ""
    width_px: int = 0
    height_px: int = 0
    orientation: int = 1
    gps_status: str = "GPS 없음"
    status: str = "위치정보 없음"
    memo: str = ""
    file_size_bytes: int = 0
    modified_ns: int = 0
    fingerprint: str = ""
    fingerprint_engine: str = ""
    linked_point_id: int = 0
    location_source: str = ""
    route_map_visible: bool = False
    spatial_map_visible: bool = False
    evidence_type: str = ""

    def has_gps(self) -> bool:
        try:
            float(self.longitude)
            float(self.latitude)
            return True
        except Exception:
            return False

    def camera_label(self) -> str:
        return " ".join(x for x in [self.camera_make, self.camera_model] if x).strip()

    def to_row(self) -> List[Any]:
        return [
            self.photo_id, self.file_name, self.captured_at, self.longitude, self.latitude,
            self.altitude_m, self.direction_deg, self.camera_label(),
            f"{self.width_px}x{self.height_px}", self.gps_status, self.status, self.memo, self.file_path,
            self.file_size_bytes, self.modified_ns, self.fingerprint, self.fingerprint_engine,
            self.linked_point_id, self.location_source,
            "Y" if self.route_map_visible else "N",
            "Y" if self.spatial_map_visible else "N",
            self.evidence_type,
        ]


@dataclass
class MapMarker:
    point_id: int
    name: str = ""
    x: str = ""
    y: str = ""
    address: str = ""
    role: str = "미지정"  # 시점/경유지/종점/제외
    team: str = "1팀"
    waypoint_order: int = 0
    visible: bool = True
    memo: str = ""
    fixed_team_assignment: bool = False
    fixed_route_endpoint: bool = False
    route_priority: bool = False

    @classmethod
    def from_point(cls, point: SurveyPoint) -> "MapMarker":
        return cls(
            point_id=point.point_id,
            name=point.name,
            x=point.x,
            y=point.y,
            address=point.address(),
            memo="",
        )

    def to_row(self) -> List[Any]:
        # 지도·경로 탭 사용자 표시/CSV용 최소 행.
        # 좌표와 내부 지점ID는 지도 렌더링/프로젝트 상태에는 보존하되 표에는 노출하지 않는다.
        return [
            self.role, self.name, self.address, self.team,
            "Y" if self.visible else "N", self.memo,
            "Y" if self.fixed_team_assignment else "N",
            "Y" if self.fixed_route_endpoint else "N",
            "Y" if self.route_priority else "N",
        ]


@dataclass
class RoutePlan:
    route_id: str
    team: str = "1팀"
    route_option: str = "최소시간 우선"
    start: str = ""
    waypoints: List[str] = field(default_factory=list)
    end: str = ""
    total_distance_m: str = ""
    total_duration_sec: str = ""
    toll_cost: str = ""
    provider: str = "경로 API"
    status: str = "설계대기"
    optimization_method: str = ""
    segment_count: int = 0
    waypoint_count: int = 0
    memo: str = ""
    path_coordinates: List[List[float]] = field(default_factory=list)
    path_segments: List[dict[str, Any]] = field(default_factory=list)

    def to_row(self) -> List[Any]:
        # 경로계획 사용자 표시/CSV용 최소 행.
        return [
            self.route_id,
            self.team,
            self.route_option,
            self.start,
            " | ".join(self.waypoints),
            self.end,
            format_distance_km(self.total_distance_m),
            format_duration_hm(self.total_duration_sec),
            format_money_won(self.toll_cost),
            format_place_count(self.waypoint_count),
            self.memo,
        ]

    def to_map_payload(self) -> dict[str, Any]:
        return {
            "route_id": self.route_id,
            "team": self.team,
            "route_option": self.route_option,
            "start": self.start,
            "waypoints": list(self.waypoints),
            "end": self.end,
            "total_distance_m": self.total_distance_m,
            "total_duration_sec": self.total_duration_sec,
            "toll_cost": self.toll_cost,
            "provider": self.provider,
            "status": self.status,
            "optimization_method": self.optimization_method,
            "segment_count": self.segment_count,
            "waypoint_count": self.waypoint_count,
            "memo": self.memo,
            "path": list(self.path_coordinates),
            "segments": list(self.path_segments),
        }


@dataclass
class RouteConstraintProfile:
    """Optional route and survey-time constraints; zero values mean unset/unlimited."""
    enabled: bool = False
    max_points_per_team: int = 0
    max_distance_km: float = 0.0
    max_duration_minutes: int = 0
    survey_minutes_per_point: int = 0
    max_total_work_minutes: int = 0
    workday_start: str = ""
    workday_end: str = ""


@dataclass
class RouteConstraintFinding:
    """Persisted record of a route constraint warning or pre-run block."""
    route_id: str = ""
    team: str = ""
    constraint: str = ""
    actual: float = 0.0
    limit: float = 0.0
    unit: str = ""
    phase: str = "사후 초과"
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    detail: str = ""

    def message(self) -> str:
        if self.detail:
            return f"{self.team}: {self.detail}"
        if self.phase in {"예상", "사후 평가"}:
            value = f"{self.actual:g}{self.unit}"
            if self.limit > 0:
                return f"{self.team}: 예상 총 작업시간 {value} (한도 {self.limit:g}{self.unit} 이내)"
            return f"{self.team}: 예상 총 작업시간 {value}"
        return f"{self.team}: {self.constraint} {self.actual:g}{self.unit} > {self.limit:g}{self.unit}"

    def to_row(self) -> List[Any]:
        return [self.created_at, self.phase, self.team, self.route_id, self.constraint,
                self.actual, self.limit, self.unit, self.message(), self.detail]


@dataclass
class TeamRouteSummary:
    team: str = "1팀"
    marker_count: int = 0
    start: str = ""
    end: str = ""
    waypoint_count: int = 0
    total_distance_m: str = ""
    total_duration_sec: str = ""
    toll_cost: str = ""
    status: str = ""
    optimization_method: str = ""
    memo: str = ""

    def to_row(self) -> List[Any]:
        # 팀별 비교표 사용자 표시/CSV용 최소 행.
        return [
            self.team,
            self.marker_count,
            format_distance_km(self.total_distance_m),
            format_duration_hm(self.total_duration_sec),
            format_money_won(self.toll_cost),
            self.memo,
        ]


@dataclass
class BuildingRegister:
    point_id: int
    input_address: str = ""
    sigungu_code: str = ""
    bjdong_code: str = ""
    plat_gb_cd: str = ""
    bun: str = ""
    ji: str = ""
    plat_plc: str = ""
    road_plat_plc: str = ""
    building_name: str = ""
    main_purpose: str = ""
    etc_purpose: str = ""
    gross_area: str = ""
    ground_floor_count: str = ""
    underground_floor_count: str = ""
    approval_date: str = ""
    register_type: str = ""
    basis_summary: str = ""
    floor_summary: str = ""
    attached_jibun_summary: str = ""
    exclusive_public_area_summary: str = ""
    sewage_treatment_info: str = ""
    housing_price_summary: str = ""
    exclusive_summary: str = ""
    region_zone_summary: str = ""
    basis_count: int = 0
    recap_title_count: int = 0
    title_count: int = 0
    floor_count: int = 0
    attached_jibun_count: int = 0
    exclusive_public_area_count: int = 0
    sewage_count: int = 0
    housing_price_count: int = 0
    exclusive_count: int = 0
    region_zone_count: int = 0
    operation_counts_json: str = "{}"
    hub_raw_data_json: str = "{}"
    queried_at: str = ""
    freshness_status: str = ""
    cached_operation_count: int = 0
    oldest_cache_age_seconds: int = 0
    status: str = "조회대기"
    memo: str = ""

    def to_row(self) -> List[Any]:
        return [
            self.point_id, self.input_address, self.sigungu_code, self.bjdong_code,
            self.plat_gb_cd, self.bun, self.ji, self.plat_plc, self.road_plat_plc,
            self.building_name, self.main_purpose, self.etc_purpose, self.gross_area,
            self.ground_floor_count, self.underground_floor_count, self.approval_date,
            self.register_type, self.basis_summary, self.floor_summary,
            self.attached_jibun_summary, self.exclusive_public_area_summary,
            self.sewage_treatment_info, self.housing_price_summary,
            self.exclusive_summary, self.region_zone_summary,
            self.basis_count, self.recap_title_count, self.title_count, self.floor_count,
            self.attached_jibun_count, self.exclusive_public_area_count, self.sewage_count,
            self.housing_price_count, self.exclusive_count, self.region_zone_count,
            self.operation_counts_json, self.hub_raw_data_json, self.status, self.memo,
        ]



@dataclass
class FieldSurveyState:
    """통합 현장조사 상태.

    v1.0.0에서는 탭 간 데이터 연동을 위한 모델을 먼저 고정하고,
    지도/경로/건축물대장 API의 실제 고도화는 후속 버전에서 이 모델을
    기준으로 연결한다.
    """
    points: List[SurveyPoint] = field(default_factory=list)
    markers: List[MapMarker] = field(default_factory=list)
    routes: List[RoutePlan] = field(default_factory=list)
    team_summaries: List[TeamRouteSummary] = field(default_factory=list)
    route_constraints: RouteConstraintProfile = field(default_factory=RouteConstraintProfile)
    route_constraint_findings: List[RouteConstraintFinding] = field(default_factory=list)
    building_registers: List[BuildingRegister] = field(default_factory=list)
    overlays: List[OverlayLayer] = field(default_factory=list)
    vworld_layers: List[VWorldLayerSelection] = field(default_factory=list)
    spatial_analysis_profile: SpatialAnalysisProfile = field(default_factory=SpatialAnalysisProfile)
    spatial_results: List[SpatialAnalysisResult] = field(default_factory=list)
    spatial_baselines: List[SpatialBaselineSnapshot] = field(default_factory=list)
    project_baselines: List[ProjectBaselineSnapshot] = field(default_factory=list)
    spatial_marker_ids: List[int] = field(default_factory=list)
    photos: List[PhotoRecord] = field(default_factory=list)
    api_usage_log: List[dict[str, Any]] = field(default_factory=list)

    def rebuild_markers_from_points(self) -> None:
        self.markers = [MapMarker.from_point(p) for p in self.points if p.x and p.y]

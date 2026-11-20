# -*- coding: utf-8 -*-
"""Project-wide deterministic data quality checks for the v2.2 workflow dashboard."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from typing import Iterable

from ..models import FieldSurveyState, SurveyPoint
from ..constants import PHOTO_EVIDENCE_TYPES
from .building_hub_freshness import assess_refresh_candidate
from ..utils.text import normalize_address_text


@dataclass(frozen=True)
class QualityIssue:
    severity: str  # 오류/주의/확인 권장
    category: str
    target: str
    item_id: str
    message: str
    action: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class DataQualityService:
    KOREA_LON_RANGE = (124.0, 132.0)
    KOREA_LAT_RANGE = (33.0, 39.8)

    @staticmethod
    def _coord(point: SurveyPoint) -> tuple[float, float] | None:
        try:
            return float(point.x), float(point.y)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
        radius = 6371008.8
        p1, p2 = radians(lat1), radians(lat2)
        dp = radians(lat2 - lat1)
        dl = radians(lon2 - lon1)
        a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
        return 2 * radius * asin(sqrt(max(0.0, min(1.0, a))))

    @classmethod
    def inspect(cls, state: FieldSurveyState) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        points_by_id = {int(p.point_id): p for p in state.points}
        address_groups: dict[str, list[SurveyPoint]] = {}
        coord_groups: dict[tuple[float, float], list[SurveyPoint]] = {}

        for point in state.points:
            target_id = str(point.point_id)
            address_key = normalize_address_text(point.address()).replace(" ", "")
            if address_key:
                address_groups.setdefault(address_key, []).append(point)
            coord = cls._coord(point)
            if coord is None:
                issues.append(QualityIssue("오류", "좌표", "address", target_id, f"{point.name or target_id}: 경위도 좌표가 비어 있거나 숫자가 아닙니다.", "주소·좌표 화면에서 좌표를 다시 확인"))
                continue
            lon, lat = coord
            if cls.KOREA_LAT_RANGE[0] <= lon <= cls.KOREA_LAT_RANGE[1] and cls.KOREA_LON_RANGE[0] <= lat <= cls.KOREA_LON_RANGE[1]:
                issues.append(QualityIssue("오류", "좌표", "address", target_id, f"{point.name or target_id}: 위·경도 값이 뒤바뀐 것으로 보입니다 ({lon:.5f}, {lat:.5f}).", "좌표 순서를 확인"))
            elif not (cls.KOREA_LON_RANGE[0] <= lon <= cls.KOREA_LON_RANGE[1] and cls.KOREA_LAT_RANGE[0] <= lat <= cls.KOREA_LAT_RANGE[1]):
                issues.append(QualityIssue("주의", "좌표", "address", target_id, f"{point.name or target_id}: 대한민국 일반 범위를 벗어난 좌표입니다 ({lon:.5f}, {lat:.5f}).", "좌표계 또는 위치를 확인"))
            else:
                coord_groups.setdefault((round(lon, 6), round(lat, 6)), []).append(point)
            if str(point.review_required).upper() == "Y":
                issues.append(QualityIssue("확인 권장", "주소", "address", target_id, f"{point.name or target_id}: 검색 결과에 수동 검토 표시가 남아 있습니다.", "주소·좌표 결과를 검토"))

        for group in address_groups.values():
            if len(group) > 1:
                ids = ", ".join(str(p.point_id) for p in group[:6])
                issues.append(QualityIssue("주의", "중복", "address", ids, f"동일/유사 주소가 {len(group)}개 지점에 존재합니다: {group[0].address()}", "중복 지점 여부 확인"))
        for group in coord_groups.values():
            if len(group) > 1:
                ids = ", ".join(str(p.point_id) for p in group[:6])
                issues.append(QualityIssue("주의", "중복", "map", ids, f"동일 좌표에 {len(group)}개 지점이 있습니다 ({group[0].x}, {group[0].y}).", "지도에서 중복 지점 확인"))

        fingerprint_groups: dict[str, list[str]] = {}
        unclassified_photos: list[str] = []
        for photo in state.photos:
            pid = str(photo.photo_id)
            path = Path(photo.file_path) if photo.file_path else None
            if not path or not path.is_file():
                issues.append(QualityIssue("오류", "사진", "photo", pid, f"{photo.file_name or pid}: 원본 사진 파일을 찾을 수 없습니다.", "원본 사진 재연결"))
            if photo.fingerprint:
                fingerprint_groups.setdefault(photo.fingerprint, []).append(pid)
            if str(photo.evidence_type or "") not in PHOTO_EVIDENCE_TYPES:
                unclassified_photos.append(pid)
            if photo.linked_point_id and photo.linked_point_id not in points_by_id:
                issues.append(QualityIssue("오류", "사진", "photo", pid, f"{photo.file_name or pid}: 연결된 지점 {photo.linked_point_id}이 현재 프로젝트에 없습니다.", "사진의 연결지점을 다시 지정"))
            if photo.linked_point_id and photo.has_gps() and photo.linked_point_id in points_by_id:
                point_coord = cls._coord(points_by_id[photo.linked_point_id])
                if point_coord:
                    try:
                        distance = cls._haversine_m(float(photo.longitude), float(photo.latitude), *point_coord)
                        if distance > 2000:
                            issues.append(QualityIssue("주의", "사진", "photo", pid, f"{photo.file_name or pid}: 연결 지점과 GPS가 약 {distance/1000:.1f}km 떨어져 있습니다.", "사진 위치와 연결지점 확인"))
                    except (TypeError, ValueError):
                        continue
        for ids in fingerprint_groups.values():
            if len(ids) > 1:
                issues.append(QualityIssue("주의", "사진", "photo", ", ".join(ids[:6]), f"동일한 사진 fingerprint가 {len(ids)}건 있습니다.", "중복 사진 여부 확인"))
        if unclassified_photos:
            issues.append(QualityIssue(
                "확인 권장", "사진", "photo", ", ".join(unclassified_photos[:8]),
                f"증거 유형이 미분류인 사진이 {len(unclassified_photos)}건 있습니다.",
                "사진 미리보기를 확인하고 전경·근경·특이사항·기타로 분류",
            ))

        point_ids = set(points_by_id)
        marker_ids = {int(m.point_id) for m in state.markers}
        missing_markers = sorted(point_ids - marker_ids)
        if missing_markers:
            issues.append(QualityIssue("확인 권장", "지도", "map", ", ".join(map(str, missing_markers[:8])), f"통합 지점 {len(missing_markers)}건이 지도 마커에 아직 반영되지 않았습니다.", "지도·경로 화면에서 마커 동기화"))
        if state.markers and not state.routes:
            issues.append(QualityIssue("확인 권장", "경로", "map", "", "지도 마커는 있으나 경로 분석 결과가 없습니다.", "필요한 경우 팀별 경로 분석 실행"))
        if state.vworld_layers and not state.spatial_results:
            issues.append(QualityIssue("확인 권장", "공간분석", "spatial", "", "공간분석 레이어는 선택되어 있으나 분석 결과가 없습니다.", "공간분석 실행 여부 확인"))

        failed_buildings = [b for b in state.building_registers if "실패" in str(b.status) or "오류" in str(b.status)]
        if failed_buildings:
            issues.append(QualityIssue("주의", "건축HUB", "building", ", ".join(str(b.point_id) for b in failed_buildings[:8]), f"건축HUB 조회 실패/오류가 {len(failed_buildings)}건 있습니다.", "실패 지점만 다시 조회"))

        failed_ids = {int(row.point_id) for row in failed_buildings}
        refresh_candidates = [
            (row, assess_refresh_candidate(row))
            for row in state.building_registers if int(row.point_id) not in failed_ids
        ]
        refresh_candidates = [(row, result) for row, result in refresh_candidates if result["candidate"]]
        if refresh_candidates:
            ids = ", ".join(str(row.point_id) for row, _result in refresh_candidates[:8])
            reasons = list(dict.fromkeys(result["reason"] for _row, result in refresh_candidates if result["reason"]))
            detail = "; ".join(reasons[:2])
            issues.append(QualityIssue(
                "확인 권장", "건축HUB", "building", ids,
                f"건축HUB 자료가 오래됐거나 operation 응답이 불완전한 재조회 후보가 {len(refresh_candidates)}건 있습니다. {detail}".strip(),
                "건축HUB 화면에서 재조회 후보를 확인하고 필요한 항목을 수동으로 다시 조회",
            ))

        rank = {"오류": 0, "주의": 1, "확인 권장": 2}
        return sorted(issues, key=lambda issue: (rank.get(issue.severity, 9), issue.category, issue.item_id))

    @staticmethod
    def summary_from_issues(issues: Iterable[QualityIssue]) -> dict[str, int | str]:
        rows = list(issues)
        errors = sum(1 for x in rows if x.severity == "오류")
        warnings = sum(1 for x in rows if x.severity == "주의")
        reviews = sum(1 for x in rows if x.severity == "확인 권장")
        if errors:
            status = "오류 확인 필요"
        elif warnings:
            status = "주의 항목 있음"
        elif reviews:
            status = "확인 권장"
        else:
            status = "정상"
        return {"errors": errors, "warnings": warnings, "reviews": reviews, "total": len(rows), "status": status}

    @classmethod
    def summary(cls, state: FieldSurveyState) -> dict[str, int | str]:
        return cls.summary_from_issues(cls.inspect(state))

    @staticmethod
    def recommended_from_issues(state: FieldSurveyState, issues: Iterable[QualityIssue]) -> tuple[str, str]:
        rows = list(issues)
        if rows:
            first = rows[0]
            return first.target, first.action
        if not state.points:
            return "address", "주소·좌표에서 조사 지점을 먼저 준비하세요."
        if state.points and not state.markers:
            return "map", "지도·경로에서 조사 지점을 마커로 반영하세요."
        if state.vworld_layers and not state.spatial_results:
            return "spatial", "선택한 레이어의 공간분석을 실행하세요."
        if state.photos and any(not p.linked_point_id for p in state.photos):
            return "photo", "현장사진의 조사 지점 연결을 확인하세요."
        return "project", "현재 프로젝트의 주요 품질검사가 완료되었습니다."

    @classmethod
    def recommended_action(cls, state: FieldSurveyState) -> tuple[str, str]:
        return cls.recommended_from_issues(state, cls.inspect(state))

    @staticmethod
    def _hub_refresh_signature(register) -> tuple:
        result = assess_refresh_candidate(register)
        return (
            bool(result["candidate"]),
            tuple(result["incomplete_operations"]),
            tuple(result["stale_operations"]),
        )

    @staticmethod
    def quick_signature(state: FieldSurveyState) -> tuple:
        """Cheap in-memory signature for dashboard quality caching; no filesystem IO."""
        return (
            tuple((p.point_id, p.x, p.y, p.road_address, p.jibun_address, p.review_required) for p in state.points),
            tuple((
                m.point_id, m.team, m.role, m.visible,
                bool(getattr(m, "fixed_team_assignment", False)),
                bool(getattr(m, "fixed_route_endpoint", False)),
                bool(getattr(m, "route_priority", False)),
            ) for m in state.markers),
            tuple((r.route_id, r.team) for r in state.routes),
            tuple((p.photo_id, p.file_path, p.fingerprint, p.linked_point_id, p.longitude, p.latitude, p.evidence_type) for p in state.photos),
            tuple((
                b.point_id, b.status, b.operation_counts_json, b.queried_at,
                b.freshness_status, b.cached_operation_count, b.oldest_cache_age_seconds,
                DataQualityService._hub_refresh_signature(b),
            ) for b in state.building_registers),
            tuple((v.code, v.visible, v.analysis_enabled) for v in state.vworld_layers),
            tuple(r.result_id for r in state.spatial_results),
        )

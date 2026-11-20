# -*- coding: utf-8 -*-
"""주소검색 결과와 통합 프로젝트 상태를 안전하게 연결한다.

기존 지점/마커의 팀·역할·메모를 보존하면서 검색 결과를 upsert하고,
주소·좌표가 실제로 변경된 지점에 종속된 경로/건축물대장 결과만 무효화한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from ..models import FieldSurveyState, MapMarker, SearchResult, SurveyPoint
from ..utils.text import normalize_space


@dataclass
class IntegrationReport:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    routes_cleared: int = 0
    route_labels_updated: int = 0
    building_rows_cleared: int = 0
    changed_point_ids: list[int] = field(default_factory=list)

    def summary(self) -> str:
        parts = [f"신규 {self.added}건", f"갱신 {self.updated}건", f"유지 {self.unchanged}건"]
        if self.skipped:
            parts.append(f"좌표없음 제외 {self.skipped}건")
        if self.routes_cleared:
            parts.append(f"기존 경로 {self.routes_cleared}건 초기화")
        elif self.route_labels_updated:
            parts.append(f"경로 지점명 {self.route_labels_updated}건 동기화")
        if self.building_rows_cleared:
            parts.append(f"변경지점 대장결과 {self.building_rows_cleared}건 초기화")
        return " · ".join(parts)


def _norm(value: str) -> str:
    return normalize_space(value).lower()


def _is_generic_name(value: str) -> bool:
    return bool(re.fullmatch(r"(?:지점|point)\s*[-_]?\s*\d+", _norm(value), flags=re.IGNORECASE))


def _address_keys_from_point(point: SurveyPoint) -> list[str]:
    values = [point.original_input, point.jibun_address, point.road_address]
    return [key for key in (_norm(x) for x in values) if key]


def _address_keys_from_result(result: SearchResult) -> list[str]:
    values = [result.original_input, result.matched_address, result.jibun_address, result.road_address]
    keys: list[str] = []
    for value in values:
        key = _norm(value)
        if key and key not in keys:
            keys.append(key)
    return keys


def _attrs_changed(old: SurveyPoint, new: SurveyPoint, attrs: tuple[str, ...]) -> bool:
    return any(str(getattr(old, a, "") or "") != str(getattr(new, a, "") or "") for a in attrs)


def _point_changed(old: SurveyPoint, new: SurveyPoint) -> bool:
    return _attrs_changed(
        old,
        new,
        ("name", "original_input", "road_address", "jibun_address", "x", "y", "tm_x", "tm_y", "tm_zone", "tm_crs"),
    )


def _route_geometry_changed(old: SurveyPoint, new: SurveyPoint) -> bool:
    # TMAP 경로 geometry의 직접 입력은 WGS84 경위도다. 지점명이나 주소만 바뀐 경우
    # API 재호출 없이 경로 라벨만 동기화한다.
    return _attrs_changed(old, new, ("x", "y"))


def _building_identity_changed(old: SurveyPoint, new: SurveyPoint) -> bool:
    # 건축물대장 조회 결과는 주소/법정동 식별자에 종속된다.
    return _attrs_changed(old, new, ("original_input", "road_address", "jibun_address"))


class StateIntegrationService:
    @staticmethod
    def merge_search_results(state: FieldSurveyState, results: Iterable[SearchResult]) -> IntegrationReport:
        report = IntegrationReport()
        existing_points = list(state.points)
        existing_markers = {int(m.point_id): m for m in state.markers}
        next_id = max([int(p.point_id) for p in existing_points] + [0]) + 1

        address_to_point: dict[str, SurveyPoint] = {}
        name_to_point: dict[str, SurveyPoint] = {}
        for point in existing_points:
            for key in _address_keys_from_point(point):
                address_to_point.setdefault(key, point)
            name_key = _norm(point.name)
            if name_key and not _is_generic_name(name_key):
                name_to_point.setdefault(name_key, point)

        changed_ids: set[int] = set()
        route_geometry_changed_ids: set[int] = set()
        building_identity_changed_ids: set[int] = set()
        renamed_points: dict[str, str] = {}
        points_by_id = {int(p.point_id): p for p in existing_points}

        for result in results:
            if not (result.x and result.y):
                report.skipped += 1
                continue
            converted = SurveyPoint.from_search_result(result)
            matched = None
            for key in _address_keys_from_result(result):
                matched = address_to_point.get(key)
                if matched is not None:
                    break
            if matched is None:
                name_key = _norm(result.point_name)
                if name_key and not _is_generic_name(name_key):
                    matched = name_to_point.get(name_key)

            if matched is None:
                proposed = int(result.row_id or 0)
                if proposed <= 0 or proposed in points_by_id:
                    proposed = next_id
                    next_id += 1
                converted.point_id = proposed
                points_by_id[proposed] = converted
                for key in _address_keys_from_point(converted):
                    address_to_point.setdefault(key, converted)
                name_key = _norm(converted.name)
                if name_key and not _is_generic_name(name_key):
                    name_to_point.setdefault(name_key, converted)
                report.added += 1
                continue

            converted.point_id = int(matched.point_id)
            converted.memo = matched.memo
            address_changed = _building_identity_changed(matched, converted)
            geometry_changed = _route_geometry_changed(matched, converted)

            # 동일 주소를 다시 검색한 경우 사용자가 보정한 건축물 조회 파라미터를 보존한다.
            # 주소가 바뀌면 과거 법정동/번지 파라미터를 새 지점에 재사용하지 않는다.
            if not address_changed:
                converted.sigungu_code = matched.sigungu_code
                converted.bjdong_code = matched.bjdong_code
                converted.plat_gb_cd = matched.plat_gb_cd
                converted.bun = matched.bun
                converted.ji = matched.ji

            if _point_changed(matched, converted):
                points_by_id[int(matched.point_id)] = converted
                point_id = int(matched.point_id)
                changed_ids.add(point_id)
                if geometry_changed:
                    route_geometry_changed_ids.add(point_id)
                if address_changed:
                    building_identity_changed_ids.add(point_id)
                old_name = str(matched.name or "").strip()
                new_name = str(converted.name or "").strip()
                if old_name and new_name and old_name != new_name:
                    renamed_points[old_name] = new_name
                report.updated += 1
            else:
                report.unchanged += 1

        state.points = sorted(points_by_id.values(), key=lambda p: int(p.point_id))

        new_markers: list[MapMarker] = []
        for point in state.points:
            marker = existing_markers.get(int(point.point_id))
            if marker is None:
                marker = MapMarker.from_point(point)
            else:
                marker.name = point.name
                marker.address = point.address()
                marker.x = point.x
                marker.y = point.y
            new_markers.append(marker)
        state.markers = new_markers

        if changed_ids:
            report.changed_point_ids = sorted(changed_ids)

            if route_geometry_changed_ids:
                # 좌표가 바뀐 경우 기존 TMAP geometry는 더 이상 유효하지 않다.
                report.routes_cleared = len(state.routes)
                state.routes = []
                state.team_summaries = []
            elif renamed_points:
                # 이름만 바뀐 경우 API 재분석 없이 저장된 경로/요약의 표시명만 동기화한다.
                for route in state.routes:
                    changed = False
                    if route.start in renamed_points:
                        route.start = renamed_points[route.start]
                        changed = True
                    mapped_waypoints = [renamed_points.get(name, name) for name in route.waypoints]
                    if mapped_waypoints != route.waypoints:
                        route.waypoints = mapped_waypoints
                        changed = True
                    if route.end in renamed_points:
                        route.end = renamed_points[route.end]
                        changed = True
                    if changed:
                        report.route_labels_updated += 1
                for summary in state.team_summaries:
                    summary.start = renamed_points.get(summary.start, summary.start)
                    summary.end = renamed_points.get(summary.end, summary.end)

            if building_identity_changed_ids:
                before = len(state.building_registers)
                state.building_registers = [
                    b for b in state.building_registers
                    if int(b.point_id or 0) not in building_identity_changed_ids
                ]
                report.building_rows_cleared = before - len(state.building_registers)

        return report

# -*- coding: utf-8 -*-
"""Sunrise Finder CSV 내보내기 서비스."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable, List

from ..constants import (
    BUILDING_REGISTER_COLUMNS,
    INTEGRATED_EXPORT_COLUMNS,
    MAP_MARKER_COLUMNS,
    OVERLAY_LAYER_COLUMNS,
    PHOTO_RECORD_COLUMNS,
    ROUTE_PLAN_COLUMNS,
    ROUTE_CONSTRAINT_COLUMNS,
    SURVEY_POINT_COLUMNS,
    TEAM_ROUTE_SUMMARY_COLUMNS,
    SPATIAL_ANALYSIS_COLUMNS,
    VWORLD_LAYER_SELECTION_COLUMNS,
)
from ..models import (
    BuildingRegister, MapMarker, OverlayLayer, PhotoRecord, RoutePlan, SurveyPoint,
    TeamRouteSummary, SpatialAnalysisProfile, SpatialAnalysisResult, VWorldLayerSelection,
    RouteConstraintFinding,
)
from .eia_spatial_presets import spatial_profile_csv_values
from .spatial_review_priority import SpatialReviewPriorityService
from .geo_export_service import export_geojson, export_kml


def write_csv(path: Path, headers: List[str], rows: Iterable[List[object]]) -> None:
    with Path(path).open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(row)


class ExportService:
    @staticmethod
    def export_points(path: Path, points: Iterable[SurveyPoint]) -> None:
        write_csv(path, SURVEY_POINT_COLUMNS, [p.to_row() for p in points])

    @staticmethod
    def export_markers(path: Path, markers: Iterable[MapMarker]) -> None:
        write_csv(path, MAP_MARKER_COLUMNS, [m.to_row() for m in markers])

    @staticmethod
    def export_overlays(path: Path, overlays: Iterable[OverlayLayer]) -> None:
        write_csv(path, OVERLAY_LAYER_COLUMNS, [o.to_row() for o in overlays])

    @staticmethod
    def export_routes(path: Path, routes: Iterable[RoutePlan]) -> None:
        write_csv(path, ROUTE_PLAN_COLUMNS, [r.to_row() for r in routes])

    @staticmethod
    def export_route_constraint_findings(path: Path, findings: Iterable[RouteConstraintFinding]) -> None:
        write_csv(path, ROUTE_CONSTRAINT_COLUMNS, [finding.to_row() for finding in findings])

    @staticmethod
    def export_spatial_results(
        path: Path,
        rows: Iterable[SpatialAnalysisResult],
        profile: SpatialAnalysisProfile | None = None,
    ) -> None:
        values = []
        for row in rows:
            review = SpatialReviewPriorityService.assess(row)
            profile_values = spatial_profile_csv_values(profile, row.vworld_layer_code)
            values.append([*row.to_row(), *profile_values, review.label, review.review_status])
        write_csv(path, SPATIAL_ANALYSIS_COLUMNS, values)

    @staticmethod
    def export_vworld_layers(path: Path, rows: Iterable[VWorldLayerSelection]) -> None:
        write_csv(path, VWORLD_LAYER_SELECTION_COLUMNS, [r.to_row() for r in rows])

    @staticmethod
    def export_team_summaries(path: Path, rows: Iterable[TeamRouteSummary]) -> None:
        write_csv(path, TEAM_ROUTE_SUMMARY_COLUMNS, [r.to_row() for r in rows])

    @staticmethod
    def export_buildings(path: Path, rows: Iterable[BuildingRegister]) -> None:
        write_csv(path, BUILDING_REGISTER_COLUMNS, [r.to_row() for r in rows])

    @staticmethod
    def export_buildings_selected(path: Path, rows: Iterable[BuildingRegister], columns: Iterable[str]) -> None:
        selected = [c for c in columns if c in BUILDING_REGISTER_COLUMNS]
        if not selected:
            selected = ["지점ID", "입력주소", "조회상태", "메모"]
        indices = [BUILDING_REGISTER_COLUMNS.index(c) for c in selected]
        out_rows = []
        for item in rows:
            source_row = item.to_row()
            out_rows.append([source_row[i] if i < len(source_row) else "" for i in indices])
        write_csv(path, selected, out_rows)

    @staticmethod
    def export_building_hub_json(path: Path, rows: Iterable[BuildingRegister]) -> None:
        payload = []
        for row in rows:
            try:
                raw = json.loads(row.hub_raw_data_json or "{}")
            except Exception:
                raw = {}
            payload.append({
                "point_id": row.point_id,
                "input_address": row.input_address,
                "status": row.status,
                "operation_counts": json.loads(row.operation_counts_json or "{}"),
                "operations": raw,
            })
        Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def export_photos(path: Path, rows: Iterable[PhotoRecord]) -> None:
        write_csv(path, PHOTO_RECORD_COLUMNS, [r.to_row() for r in rows])

    @staticmethod
    def export_integrated(
        path: Path,
        points: Iterable[SurveyPoint],
        markers: Iterable[MapMarker],
        routes: Iterable[RoutePlan],
        buildings: Iterable[BuildingRegister],
    ) -> None:
        marker_by_id = {str(m.point_id): m for m in markers}
        building_by_id = {str(b.point_id): b for b in buildings}
        # 지점별 route_id 역색인
        route_by_name: dict[str, str] = {}
        for route in routes:
            for name in [route.start] + list(route.waypoints) + [route.end]:
                if name:
                    route_by_name.setdefault(str(name), route.route_id)
        rows = []
        for point in points:
            marker = marker_by_id.get(str(point.point_id))
            building = building_by_id.get(str(point.point_id))
            rows.append([
                point.point_id,
                point.name,
                point.address(),
                point.x,
                point.y,
                marker.team if marker else "",
                marker.role if marker else "",
                route_by_name.get(point.name, ""),
                building.building_name if building else "",
                building.main_purpose if building else "",
                building.gross_area if building else "",
                (f"지상 {building.ground_floor_count} / 지하 {building.underground_floor_count}" if building else ""),
                building.sewage_treatment_info if building else "",
                point.memo,
            ])
        write_csv(path, INTEGRATED_EXPORT_COLUMNS, rows)

    @staticmethod
    def export_all_package(
        folder: Path,
        file_prefix: str,
        points: Iterable[SurveyPoint],
        markers: Iterable[MapMarker],
        routes: Iterable[RoutePlan],
        team_summaries: Iterable[TeamRouteSummary],
        buildings: Iterable[BuildingRegister],
        overlays: Iterable[OverlayLayer] = (),
        photos: Iterable[PhotoRecord] = (),
        vworld_layers: Iterable[VWorldLayerSelection] = (),
        spatial_results: Iterable[SpatialAnalysisResult] = (),
        spatial_profile: SpatialAnalysisProfile | None = None,
        route_constraint_findings: Iterable[RouteConstraintFinding] = (),
    ) -> dict[str, Path]:
        """현장조사 산출 CSV를 한 폴더에 일괄 저장한다."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        prefix = str(file_prefix or "Sunrise_Finder")
        points = list(points)
        markers = list(markers)
        routes = list(routes)
        team_summaries = list(team_summaries)
        buildings = list(buildings)
        overlays = list(overlays)
        photos = list(photos)
        vworld_layers = list(vworld_layers)
        spatial_results = list(spatial_results)
        route_constraint_findings = list(route_constraint_findings)
        outputs = {
            "survey_points": folder / f"{prefix}_SURVEY_POINTS.csv",
            "map_markers": folder / f"{prefix}_MAP_MARKERS.csv",
            "route_plans": folder / f"{prefix}_ROUTE_PLANS.csv",
            "team_comparison": folder / f"{prefix}_TEAM_COMPARISON.csv",
            "building_hub": folder / f"{prefix}_BUILDING_HUB.csv",
            "integrated_survey": folder / f"{prefix}_INTEGRATED_SURVEY.csv",
            "field_photos": folder / f"{prefix}_FIELD_PHOTOS.csv",
            "route_constraint_findings": folder / f"{prefix}_ROUTE_CONSTRAINT_FINDINGS.csv",
        }
        ExportService.export_points(outputs["survey_points"], points)
        ExportService.export_markers(outputs["map_markers"], markers)
        ExportService.export_routes(outputs["route_plans"], routes)
        ExportService.export_team_summaries(outputs["team_comparison"], team_summaries)
        ExportService.export_buildings(outputs["building_hub"], buildings)
        ExportService.export_integrated(outputs["integrated_survey"], points, markers, routes, buildings)
        ExportService.export_photos(outputs["field_photos"], photos)
        ExportService.export_route_constraint_findings(outputs["route_constraint_findings"], route_constraint_findings)
        if overlays:
            outputs["project_overlays"] = folder / f"{prefix}_PROJECT_OVERLAYS.csv"
            ExportService.export_overlays(outputs["project_overlays"], overlays)
        if vworld_layers:
            outputs["vworld_layers"] = folder / f"{prefix}_VWORLD_LAYERS.csv"
            ExportService.export_vworld_layers(outputs["vworld_layers"], vworld_layers)
        if spatial_results:
            outputs["spatial_review"] = folder / f"{prefix}_SPATIAL_REVIEW.csv"
            ExportService.export_spatial_results(outputs["spatial_review"], spatial_results, spatial_profile)
        # GIS 반출: 마커/경로가 있을 때만 생성한다(QGIS·구글어스·모바일 GPS 앱용).
        if markers or routes:
            try:
                outputs["geojson"] = export_geojson(folder / f"{prefix}_MAP.geojson", markers, routes, overlays)
                outputs["kml"] = export_kml(folder / f"{prefix}_MAP.kml", markers, routes, overlays=overlays)
            except Exception:
                # GIS 반출 실패가 CSV 패키지 전체를 막지 않도록 한다.
                pass
        return outputs

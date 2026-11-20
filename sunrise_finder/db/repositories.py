# -*- coding: utf-8 -*-
"""프로젝트 SQLite 저장용 repository.

schema.sql의 업무 테이블(survey_points, route_plans, building_registers,
photo_records)에 FieldSurveyState를 일괄 저장한다.
프로젝트 패키지 내보내기 시 CSV와 함께 project.sqlite3를 생성해,
대량 조사 결과를 SQL로 직접 질의(SQLite 뷰어/파이썬/엑셀 파워쿼리)할 수 있게 한다.
"""
from __future__ import annotations

import sqlite3
from typing import Iterable

from ..models import BuildingRegister, PhotoRecord, RoutePlan, SurveyPoint


class SurveyPointRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def upsert_many(self, points: Iterable[SurveyPoint], commit: bool = True) -> None:
        self.connection.executemany(
            """
            INSERT OR REPLACE INTO survey_points
            (point_id, name, original_input, road_address, jibun_address, x, y,
             tm_x, tm_y, tm_zone, tm_crs, source_api, source_layer, spatial_relation,
             source_distance_m, confidence_score, review_required, memo,
             sigungu_code, bjdong_code, plat_gb_cd, bun, ji)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (p.point_id, p.name, p.original_input, p.road_address, p.jibun_address, p.x, p.y,
                 p.tm_x, p.tm_y, p.tm_zone, p.tm_crs,
                 p.source_api, p.source_layer, p.spatial_relation, p.source_distance_m,
                 p.confidence_score, p.review_required, p.memo,
                 p.sigungu_code, p.bjdong_code, p.plat_gb_cd, p.bun, p.ji)
                for p in points
            ],
        )
        if commit:
            self.connection.commit()


class RoutePlanRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def upsert_many(self, routes: Iterable[RoutePlan], commit: bool = True) -> None:
        self.connection.executemany(
            """
            INSERT OR REPLACE INTO route_plans
            (route_id, team, route_option, start, waypoints, "end", total_distance_m,
             total_duration_sec, toll_cost, provider, status, optimization_method,
             segment_count, waypoint_count, memo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (r.route_id, r.team, r.route_option, r.start, " | ".join(r.waypoints), r.end,
                 r.total_distance_m, r.total_duration_sec, r.toll_cost, getattr(r, "provider", ""),
                 r.status, r.optimization_method, r.segment_count, r.waypoint_count, r.memo)
                for r in routes
            ],
        )
        if commit:
            self.connection.commit()


class BuildingRegisterRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def upsert_many(self, rows: Iterable[BuildingRegister], commit: bool = True) -> None:
        self.connection.executemany(
            """
            INSERT OR REPLACE INTO building_registers
            (point_id, input_address, sigungu_code, bjdong_code, plat_gb_cd, bun, ji,
             plat_plc, road_plat_plc, building_name, main_purpose, etc_purpose, gross_area,
             ground_floor_count, underground_floor_count, approval_date, register_type,
             basis_summary, floor_summary, attached_jibun_summary, exclusive_public_area_summary,
             sewage_treatment_info, housing_price_summary, exclusive_summary, region_zone_summary,
             basis_count, recap_title_count, title_count, floor_count, attached_jibun_count,
             exclusive_public_area_count, sewage_count, housing_price_count, exclusive_count,
             region_zone_count, operation_counts_json, hub_raw_data_json, status, memo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [tuple(b.to_row()) for b in rows],
        )
        if commit:
            self.connection.commit()


class PhotoRecordRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def upsert_many(self, rows: Iterable[PhotoRecord], commit: bool = True) -> None:
        self.connection.executemany(
            """
            INSERT OR REPLACE INTO photo_records
            (photo_id, file_path, file_name, captured_at, longitude, latitude, altitude_m,
             direction_deg, camera_make, camera_model, width_px, height_px, orientation,
             gps_status, status, memo, file_size_bytes, modified_ns, fingerprint,
             fingerprint_engine, linked_point_id, location_source, route_map_visible, spatial_map_visible,
             evidence_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (p.photo_id, p.file_path, p.file_name, p.captured_at, p.longitude, p.latitude,
                 p.altitude_m, p.direction_deg, p.camera_make, p.camera_model, p.width_px,
                 p.height_px, p.orientation, p.gps_status, p.status, p.memo,
                 p.file_size_bytes, p.modified_ns, p.fingerprint, p.fingerprint_engine,
                 p.linked_point_id, p.location_source, int(bool(p.route_map_visible)),
                 int(bool(p.spatial_map_visible)), p.evidence_type)
                for p in rows
            ],
        )
        if commit:
            self.connection.commit()

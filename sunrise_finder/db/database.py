# -*- coding: utf-8 -*-
"""SQLite project database with explicit migrations and query indexes."""
from __future__ import annotations

import sqlite3
import json
from dataclasses import asdict
from pathlib import Path


class ProjectDatabase:
    CURRENT_SCHEMA_VERSION = 5

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=15)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    @staticmethod
    def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
        return {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}

    @classmethod
    def _ensure_column(cls, conn: sqlite3.Connection, table: str, name: str, ddl: str) -> None:
        if name not in cls._table_columns(conn, table):
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {ddl}')

    def _apply_compatibility_columns(self, conn: sqlite3.Connection) -> None:
        photo_additions = {
            "file_size_bytes": "INTEGER NOT NULL DEFAULT 0",
            "modified_ns": "INTEGER NOT NULL DEFAULT 0",
            "fingerprint": "TEXT NOT NULL DEFAULT ''",
            "fingerprint_engine": "TEXT NOT NULL DEFAULT ''",
            "linked_point_id": "INTEGER NOT NULL DEFAULT 0",
            "location_source": "TEXT NOT NULL DEFAULT ''",
            "route_map_visible": "INTEGER NOT NULL DEFAULT 0",
            "spatial_map_visible": "INTEGER NOT NULL DEFAULT 0",
            "evidence_type": "TEXT NOT NULL DEFAULT ''",
        }
        for name, ddl in photo_additions.items():
            self._ensure_column(conn, "photo_records", name, ddl)
        point_additions = {
            "tm_x": "TEXT NOT NULL DEFAULT ''",
            "tm_y": "TEXT NOT NULL DEFAULT ''",
            "tm_zone": "TEXT NOT NULL DEFAULT ''",
            "tm_crs": "TEXT NOT NULL DEFAULT ''",
            "source_layer": "TEXT NOT NULL DEFAULT ''",
            "spatial_relation": "TEXT NOT NULL DEFAULT ''",
            "source_distance_m": "TEXT NOT NULL DEFAULT ''",
        }
        for name, ddl in point_additions.items():
            self._ensure_column(conn, "survey_points", name, ddl)
        building_additions = {
            "basis_summary": "TEXT NOT NULL DEFAULT ''",
            "attached_jibun_summary": "TEXT NOT NULL DEFAULT ''",
            "exclusive_public_area_summary": "TEXT NOT NULL DEFAULT ''",
            "housing_price_summary": "TEXT NOT NULL DEFAULT ''",
            "exclusive_summary": "TEXT NOT NULL DEFAULT ''",
            "region_zone_summary": "TEXT NOT NULL DEFAULT ''",
            "basis_count": "INTEGER NOT NULL DEFAULT 0",
            "attached_jibun_count": "INTEGER NOT NULL DEFAULT 0",
            "exclusive_public_area_count": "INTEGER NOT NULL DEFAULT 0",
            "housing_price_count": "INTEGER NOT NULL DEFAULT 0",
            "exclusive_count": "INTEGER NOT NULL DEFAULT 0",
            "region_zone_count": "INTEGER NOT NULL DEFAULT 0",
            "operation_counts_json": "TEXT NOT NULL DEFAULT '{}'",
            "hub_raw_data_json": "TEXT NOT NULL DEFAULT '{}'",
        }
        for name, ddl in building_additions.items():
            self._ensure_column(conn, "building_registers", name, ddl)

    def initialize(self, schema_path: Path | None = None) -> None:
        schema = Path(schema_path or Path(__file__).with_name("schema.sql"))
        migrations_dir = Path(__file__).with_name("migrations")
        with self.connect() as conn:
            conn.executescript(schema.read_text(encoding="utf-8"))
            self._apply_compatibility_columns(conn)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            applied = {int(row[0]) for row in conn.execute("SELECT version FROM schema_migrations")}
            for migration in sorted(migrations_dir.glob("*.sql")):
                try:
                    version = int(migration.stem.split("_", 1)[0])
                except Exception:
                    continue
                if version in applied:
                    continue
                conn.executescript(migration.read_text(encoding="utf-8"))
                conn.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES (?, ?)",
                    (version, migration.name),
                )
            conn.commit()

    def save_state(self, state) -> None:
        """Persist the current state atomically using repository upserts."""
        from .repositories import (
            BuildingRegisterRepository,
            PhotoRecordRepository,
            RoutePlanRepository,
            SurveyPointRepository,
        )

        self.initialize()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            SurveyPointRepository(conn).upsert_many(state.points, commit=False)
            RoutePlanRepository(conn).upsert_many(state.routes, commit=False)
            BuildingRegisterRepository(conn).upsert_many(state.building_registers, commit=False)
            PhotoRecordRepository(conn).upsert_many(state.photos, commit=False)

            conn.execute("DELETE FROM project_overlays")
            for layer in getattr(state, "overlays", []):
                conn.execute(
                    "INSERT INTO project_overlays(layer_id,name,analysis_role,source_layer_id,buffer_distance_m,payload_json) VALUES (?,?,?,?,?,?)",
                    (layer.layer_id, layer.name, layer.analysis_role, layer.source_layer_id,
                     float(layer.buffer_distance_m or 0), json.dumps(asdict(layer), ensure_ascii=False)),
                )
            conn.execute("DELETE FROM vworld_layer_selection")
            for item in getattr(state, "vworld_layers", []):
                conn.execute(
                    "INSERT INTO vworld_layer_selection(code,name,category,visible,analysis_enabled,opacity,memo) VALUES (?,?,?,?,?,?,?)",
                    (item.code, item.name, item.category, int(bool(item.visible)),
                     int(bool(item.analysis_enabled)), float(item.opacity or 0.55), item.memo),
                )
            conn.execute("DELETE FROM spatial_analysis_results")
            for item in getattr(state, "spatial_results", []):
                conn.execute(
                    "INSERT INTO spatial_analysis_results(result_id,source_layer_id,vworld_layer_code,vworld_layer_name,feature_name,relation,distance_m,intersection_area_sqm,added_to_points,status,memo,geometry_json,properties_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (item.result_id, item.source_layer_id, item.vworld_layer_code, item.vworld_layer_name,
                     item.feature_name, item.relation, float(item.distance_m or 0),
                     float(item.intersection_area_sqm or 0), int(bool(item.added_to_points)),
                     item.status, item.memo, json.dumps(item.geometry, ensure_ascii=False),
                     json.dumps(item.properties, ensure_ascii=False)),
                )
            conn.commit()

    def schema_version(self) -> int:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
            return int(row[0] or 0)

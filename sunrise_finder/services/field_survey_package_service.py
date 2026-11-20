# -*- coding: utf-8 -*-
"""Field-survey transfer package built on the existing project workspace contract.

The service does not invent a second project format. It reuses ProjectService's
portable workspace and adds a small field manifest plus a photo-evidence index,
then creates one ZIP for handoff to another PC or field team.
"""
from __future__ import annotations

import csv
import base64
import html
import json
import math
import struct
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any

from ..constants import APP_NAME, APP_VERSION, PHOTO_EVIDENCE_TYPES
from ..models import FieldSurveyState
from ..utils.ascii_names import ascii_slug
from .atomic_io import atomic_write_json
from .project_service import ProjectService, state_counts


class FieldSurveyPackageService:
    MANIFEST_NAME = "FIELD_SURVEY_PACKAGE.json"
    PHOTO_EVIDENCE_NAME = "PHOTO_EVIDENCE.csv"
    TEAM_VISIT_ORDER_NAME = "TEAM_VISIT_ORDER.csv"
    PHOTO_CHECKLIST_NAME = "PHOTO_CHECKLIST.csv"
    MOBILE_GUIDE_NAME = "MOBILE_FIELD_GUIDE.html"
    REQUIRED_PHOTO_TYPES = ("전경", "근경", "특이사항")
    MAX_OFFLINE_MAP_BYTES = 16 * 1024 * 1024
    MAX_OFFLINE_MAP_PIXELS = 40_000_000
    PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

    @staticmethod
    def _visit_schedules(state: FieldSurveyState) -> dict[str, list[dict[str, Any]]]:
        """Build deterministic team visit lists without changing project state."""
        points_by_id = {int(point.point_id): point for point in state.points}
        grouped: dict[str, list[Any]] = {}
        covered_ids: set[int] = set()
        for marker in state.markers:
            try:
                point_id = int(marker.point_id)
            except (TypeError, ValueError):
                continue
            covered_ids.add(point_id)
            if not marker.visible or str(marker.role or "") == "제외":
                continue
            grouped.setdefault(str(marker.team or "미배정"), []).append(marker)

        schedules: dict[str, list[dict[str, Any]]] = {}
        for team in sorted(grouped, key=str.casefold):
            markers = grouped[team]

            def order_key(marker: Any) -> tuple[int, int, int]:
                role = str(marker.role or "미지정")
                point_id = int(marker.point_id)
                if role == "시점":
                    return (0, 0, point_id)
                if role == "종점":
                    return (2, 0, point_id)
                try:
                    order = int(marker.waypoint_order or 0)
                except (TypeError, ValueError):
                    order = 0
                return (1, order if order > 0 else 10**9, point_id)

            rows: list[dict[str, Any]] = []
            for index, marker in enumerate(sorted(markers, key=order_key), start=1):
                point_id = int(marker.point_id)
                point = points_by_id.get(point_id)
                rows.append({
                    "team": team,
                    "order": index,
                    "role": str(marker.role or "미지정"),
                    "point_id": point_id,
                    "name": str((point.name if point else "") or marker.name or f"지점 {point_id}"),
                    "address": str((point.address() if point else "") or marker.address or ""),
                    "longitude": str((point.x if point else "") or marker.x or ""),
                    "latitude": str((point.y if point else "") or marker.y or ""),
                    "memo": str(marker.memo or ""),
                })
            schedules[team] = rows

        unassigned = [point for point in state.points if int(point.point_id) not in covered_ids]
        if unassigned:
            rows = []
            for index, point in enumerate(sorted(unassigned, key=lambda item: int(item.point_id)), start=1):
                rows.append({
                    "team": "미배정",
                    "order": index,
                    "role": "미배정",
                    "point_id": int(point.point_id),
                    "name": str(point.name or f"지점 {point.point_id}"),
                    "address": point.address(),
                    "longitude": str(point.x or ""),
                    "latitude": str(point.y or ""),
                    "memo": str(point.memo or ""),
                })
            schedules["미배정"] = rows
        return schedules

    @staticmethod
    def _write_team_visit_order(path: Path, schedules: dict[str, list[dict[str, Any]]], photo_counts: dict[int, int]) -> None:
        with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["팀", "방문순서", "역할", "지점ID", "지점명", "주소", "경도(WGS84)", "위도(WGS84)", "연결사진수", "메모"])
            for team_rows in schedules.values():
                for row in team_rows:
                    writer.writerow([
                        row["team"], row["order"], row["role"], row["point_id"], row["name"],
                        row["address"], row["longitude"], row["latitude"],
                        photo_counts.get(row["point_id"], 0), row["memo"],
                    ])

    @classmethod
    def _write_photo_checklist(
        cls,
        path: Path,
        schedules: dict[str, list[dict[str, Any]]],
        photo_counts: dict[int, int],
        photo_type_counts: dict[tuple[int, str], int] | None = None,
    ) -> int:
        item_count = 0
        with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([
                "팀", "방문순서", "지점ID", "지점명", "주소", "경도(WGS84)", "위도(WGS84)",
                "촬영항목", "완료확인", "지점연결사진수", "분류검토", "분류사진수",
            ])
            for team_rows in schedules.values():
                for row in team_rows:
                    for photo_type in cls.REQUIRED_PHOTO_TYPES:
                        writer.writerow([
                            row["team"], row["order"], row["point_id"], row["name"], row["address"],
                            row["longitude"], row["latitude"], photo_type, "미확인",
                            photo_counts.get(row["point_id"], 0), "담당자 확인 필요",
                            (photo_type_counts or {}).get((row["point_id"], photo_type), 0),
                        ])
                        item_count += 1
        return item_count

    @staticmethod
    def _route_svg(rows: list[dict[str, Any]]) -> str:
        coords: list[tuple[dict[str, Any], float, float]] = []
        for row in rows:
            try:
                lon, lat = float(row["longitude"]), float(row["latitude"])
            except (TypeError, ValueError):
                continue
            if math.isfinite(lon) and math.isfinite(lat):
                coords.append((row, lon, lat))
        if not coords:
            return "<p class=\"empty\">표시할 좌표가 없습니다.</p>"
        width, height, pad = 720.0, 260.0, 28.0
        min_lon = min(item[1] for item in coords)
        max_lon = max(item[1] for item in coords)
        min_lat = min(item[2] for item in coords)
        max_lat = max(item[2] for item in coords)
        lon_span = max(max_lon - min_lon, 1e-9)
        lat_span = max(max_lat - min_lat, 1e-9)

        def xy(lon: float, lat: float) -> tuple[float, float]:
            return (
                pad + (lon - min_lon) / lon_span * (width - 2 * pad),
                height - pad - (lat - min_lat) / lat_span * (height - 2 * pad),
            )

        points = [xy(lon, lat) for _row, lon, lat in coords]
        polyline = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
        markers = []
        for (row, lon, lat), (x, y) in zip(coords, points):
            name = html.escape(str(row["name"]), quote=True)
            order = html.escape(str(row["order"]), quote=True)
            markers.append(
                f'<g><title>{order}. {name} ({lat:.6f}, {lon:.6f})</title>'
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9"></circle>'
                f'<text x="{x:.1f}" y="{y + 4:.1f}" text-anchor="middle">{order}</text></g>'
            )
        return (
            '<svg class="route-overview" viewBox="0 0 720 260" role="img" aria-label="좌표 방문 순서 개요">'
            f'<polyline points="{polyline}"></polyline>{"".join(markers)}</svg>'
        )

    @classmethod
    def _read_offline_map_snapshot(cls, path: Path | str | None) -> tuple[bytes | None, dict[str, Any]]:
        status: dict[str, Any] = {"included": False, "reason": "not_provided", "byte_count": 0}
        if not path:
            return None, status
        try:
            data = Path(path).read_bytes()
        except OSError:
            status["reason"] = "not_readable"
            return None, status
        status["byte_count"] = len(data)
        if len(data) > cls.MAX_OFFLINE_MAP_BYTES:
            status["reason"] = "too_large"
            return None, status
        if (len(data) < 33 or not data.startswith(cls.PNG_SIGNATURE)
                or struct.unpack_from(">I", data, 8)[0] != 13 or data[12:16] != b"IHDR"):
            status["reason"] = "invalid_png"
            return None, status
        expected_crc = struct.unpack_from(">I", data, 29)[0]
        actual_crc = zlib.crc32(data[12:29]) & 0xFFFFFFFF
        if expected_crc != actual_crc:
            status["reason"] = "invalid_png_header"
            return None, status
        width, height = struct.unpack_from(">II", data, 16)
        if width < 1 or height < 1 or width * height > cls.MAX_OFFLINE_MAP_PIXELS:
            status["reason"] = "invalid_png_dimensions"
            return None, status
        status.update({"included": True, "reason": "", "width_px": width, "height_px": height})
        return data, status

    @classmethod
    def _render_mobile_guide(
        cls,
        state: FieldSurveyState,
        project_name: str,
        schedules: dict[str, list[dict[str, Any]]],
        photo_counts: dict[int, int],
        map_data_uri: str = "",
        photo_type_counts: dict[tuple[int, str], int] | None = None,
    ) -> str:
        sections = []
        routes_by_team: dict[str, list[Any]] = {}
        for route in state.routes:
            routes_by_team.setdefault(str(route.team or "미배정"), []).append(route)
        for team, rows in schedules.items():
            cards = []
            for row in rows:
                address = html.escape(str(row["address"] or "주소 없음"))
                name = html.escape(str(row["name"]))
                role = html.escape(str(row["role"]))
                coordinate = html.escape(
                    f'{row["latitude"]}, {row["longitude"]}'
                    if row["latitude"] and row["longitude"] else "좌표 없음"
                )
                checks = "".join(
                    f'<li><span class="box">□</span>{html.escape(photo_type)} 촬영·확인 '
                    f'(프로젝트 분류사진 {(photo_type_counts or {}).get((int(row["point_id"]), photo_type), 0)}건)</li>'
                    for photo_type in cls.REQUIRED_PHOTO_TYPES
                )
                cards.append(
                    f'<article class="point"><div class="point-head"><span class="number">{row["order"]}</span>'
                    f'<div><h3>{name}</h3><small>{role} · 지점 ID {row["point_id"]}</small></div></div>'
                    f'<p>{address}</p><p class="coord">{coordinate}</p>'
                    f'<p class="photo-count">프로젝트 연결 사진 {photo_counts.get(row["point_id"], 0)}건 · '
                    f'촬영 항목은 모두 현장 확인 필요</p><ul>{checks}</ul></article>'
                )
            route_cards = []
            for route in routes_by_team.get(team, []):
                try:
                    km = float(route.total_distance_m or 0) / 1000.0
                except (TypeError, ValueError):
                    km = 0.0
                try:
                    minutes = round(float(route.total_duration_sec or 0) / 60.0)
                except (TypeError, ValueError):
                    minutes = 0
                route_cards.append(
                    f'<p class="route-meta">{html.escape(str(route.route_option or "경로"))}: '
                    f'{html.escape(str(route.status or "상태 미확인"))} · {km:.1f} km · {minutes}분</p>'
                )
                route_path = " → ".join(
                    [str(route.start or ""), *(str(item) for item in (route.waypoints or [])), str(route.end or "")]
                ).strip(" →")
                if route_path:
                    route_cards.append(f'<p class="route-meta">경로: {html.escape(route_path)}</p>')
            sections.append(
                f'<section><h2>{html.escape(team)}</h2>'
                '<p class="map-note">아래 도식은 좌표와 방문순서 개요이며 도로망이나 실제 이동경로를 나타내지 않습니다. 위 지도 캡처에서 경로를 확인하세요.</p>'
                f'{cls._route_svg(rows)}{"".join(route_cards)}{"".join(cards)}</section>'
            )
        safe_name = html.escape(project_name or "현장조사", quote=True)
        map_section = (
            '<section class="offline-map"><h2>지도 스냅샷</h2>'
            f'<img src="{map_data_uri}" alt="지도·경로 탭 정적 스냅샷">'
            '<p class="map-note">지도·경로 탭을 캡처한 정적 이미지입니다. 최신 교통·통행 상황은 현장에서 확인하세요.</p></section>'
            if map_data_uri else
            '<section class="offline-map"><h2>지도 스냅샷</h2>'
            '<p class="map-note">포함 가능한 PNG 지도 캡처가 없습니다. 팀별 도식은 좌표·방문순서 개요만 표시합니다.</p></section>'
        )
        return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>{safe_name} 현장조사 안내</title>
<style>
*{{box-sizing:border-box}}body{{font-family:Arial,'Malgun Gothic',sans-serif;margin:0;background:#f1f5f9;color:#172033}}
header{{padding:20px;background:#12324d;color:#fff}}main{{max-width:900px;margin:auto;padding:12px}}
section{{background:#fff;border-radius:12px;padding:14px;margin:14px 0;box-shadow:0 2px 8px #0f27421a}}
h1{{font-size:1.3rem;margin:0}}h2{{font-size:1.15rem;color:#12324d;margin:4px 0 10px}}
.route-overview{{display:block;width:100%;height:auto;background:#f8fafc;border:1px solid #dbe5ef;border-radius:8px}}
.route-overview polyline{{fill:none;stroke:#e16b2f;stroke-width:3;stroke-dasharray:6 5}}
.route-overview circle{{fill:#176b87;stroke:white;stroke-width:2}}.route-overview text{{fill:white;font-size:10px;font-weight:bold}}
.offline-map img{{display:block;width:100%;height:auto;border:1px solid #dbe5ef;border-radius:8px}}
.map-note,.photo-count,.route-meta{{font-size:.85rem;color:#52657a}}.point{{border-top:1px solid #e2e8f0;padding:12px 2px}}
.point-head{{display:flex;gap:10px;align-items:center}}.number{{display:grid;place-items:center;background:#176b87;color:white;border-radius:50%;width:30px;height:30px;flex:none}}
h3{{margin:0;font-size:1rem}}small,.coord{{color:#52657a}}.point p{{margin:7px 0}}
ul{{list-style:none;padding:0;margin:8px 0;display:flex;gap:12px;flex-wrap:wrap}}li{{font-size:.9rem}}.box{{font-size:1.2rem;margin-right:5px}}
.empty{{padding:16px;color:#64748b}}@media print{{body{{background:white}}section{{box-shadow:none;break-inside:avoid}}}}
</style></head><body><header><h1>{safe_name} · 현장조사 안내</h1><p>오프라인 사용 가능 · 방문순서와 연결사진 수는 프로젝트 저장자료 기준입니다.</p></header>
<main>{map_section}{''.join(sections)}</main></body></html>"""

    @staticmethod
    def _photo_evidence_rows(state: FieldSurveyState) -> list[list[Any]]:
        rows: list[list[Any]] = []
        for photo in state.photos:
            path = Path(str(photo.file_path or "")) if str(photo.file_path or "") else None
            rows.append([
                photo.photo_id,
                photo.file_name,
                photo.captured_at,
                photo.longitude,
                photo.latitude,
                photo.linked_point_id,
                photo.location_source,
                photo.fingerprint_engine,
                photo.fingerprint,
                int(photo.file_size_bytes or 0),
                "Y" if path and path.is_file() else "N",
                photo.status,
                photo.memo,
                photo.evidence_type or "미분류",
            ])
        return rows

    @staticmethod
    def export(
        root_folder: Path,
        state: FieldSurveyState,
        project_name: str,
        memo: str = "",
        map_snapshot_path: Path | str | None = None,
    ) -> dict[str, Path]:
        root_folder = Path(root_folder)
        root_folder.mkdir(parents=True, exist_ok=True)
        outputs = ProjectService.export_project_package(root_folder, state, project_name, memo)
        workspace = Path(outputs["workspace"])
        photo_counts: dict[int, int] = {}
        for photo in state.photos:
            try:
                point_id = int(photo.linked_point_id or 0)
            except (TypeError, ValueError):
                continue
            if point_id:
                photo_counts[point_id] = photo_counts.get(point_id, 0) + 1
        schedules = FieldSurveyPackageService._visit_schedules(state)
        photo_type_counts: dict[tuple[int, str], int] = {}
        for photo in state.photos:
            try:
                point_id = int(photo.linked_point_id or 0)
            except (TypeError, ValueError):
                continue
            photo_type = str(photo.evidence_type or "")
            if point_id and photo_type in FieldSurveyPackageService.REQUIRED_PHOTO_TYPES:
                key = (point_id, photo_type)
                photo_type_counts[key] = photo_type_counts.get(key, 0) + 1
        type_counts = {
            photo_type: sum(1 for photo in state.photos if str(photo.evidence_type or "") == photo_type)
            for photo_type in PHOTO_EVIDENCE_TYPES
        }
        classified_photo_count = sum(1 for photo in state.photos if str(photo.evidence_type or "") in PHOTO_EVIDENCE_TYPES)
        unclassified_photo_count = len(state.photos) - classified_photo_count
        map_snapshot_bytes, map_status = FieldSurveyPackageService._read_offline_map_snapshot(map_snapshot_path)
        map_snapshot_copy = None
        map_data_uri = ""
        if map_snapshot_bytes is not None:
            map_snapshot_copy = workspace / "02_maps" / "FIELD_SURVEY_OVERVIEW.png"
            map_snapshot_copy.parent.mkdir(parents=True, exist_ok=True)
            map_snapshot_copy.write_bytes(map_snapshot_bytes)
            map_data_uri = "data:image/png;base64," + base64.b64encode(map_snapshot_bytes).decode("ascii")

        visit_order_path = workspace / "07_reports" / FieldSurveyPackageService.TEAM_VISIT_ORDER_NAME
        photo_checklist_path = workspace / "07_reports" / FieldSurveyPackageService.PHOTO_CHECKLIST_NAME
        mobile_guide_path = workspace / "07_reports" / FieldSurveyPackageService.MOBILE_GUIDE_NAME
        visit_order_path.parent.mkdir(parents=True, exist_ok=True)
        FieldSurveyPackageService._write_team_visit_order(visit_order_path, schedules, photo_counts)
        checklist_count = FieldSurveyPackageService._write_photo_checklist(
            photo_checklist_path, schedules, photo_counts, photo_type_counts
        )
        mobile_guide_path.write_text(
            FieldSurveyPackageService._render_mobile_guide(
                state, project_name, schedules, photo_counts, map_data_uri, photo_type_counts
            ),
            encoding="utf-8",
        )

        evidence_path = workspace / "03_photos" / FieldSurveyPackageService.PHOTO_EVIDENCE_NAME
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        with evidence_path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([
                "사진ID", "파일명", "촬영시각", "경도", "위도", "연결지점ID", "위치출처",
                "지문엔진", "파일지문", "파일크기(bytes)", "원본존재", "처리상태", "메모",
                "증거유형",
            ])
            writer.writerows(FieldSurveyPackageService._photo_evidence_rows(state))

        missing_photos = sum(
            1 for photo in state.photos
            if not str(photo.file_path or "") or not Path(str(photo.file_path)).is_file()
        )
        manifest_path = workspace / FieldSurveyPackageService.MANIFEST_NAME
        manifest = {
            "schema_version": "1.0",
            "package_type": "field_survey_transfer",
            "app_name": APP_NAME,
            "app_version": APP_VERSION,
            "project_name": project_name,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "counts": state_counts(state),
            "photo_evidence": {
                "record_count": len(state.photos),
                "missing_original_count": missing_photos,
                "classified_count": classified_photo_count,
                "unclassified_count": unclassified_photo_count,
                "type_counts": type_counts,
                "types_are_user_assigned": True,
                "index_file": f"03_photos/{FieldSurveyPackageService.PHOTO_EVIDENCE_NAME}",
            },
            "field_automation": {
                "planned_point_count": sum(len(rows) for rows in schedules.values()),
                "team_count": len(schedules),
                "photo_checklist_item_count": checklist_count,
                "team_visit_order_file": f"07_reports/{FieldSurveyPackageService.TEAM_VISIT_ORDER_NAME}",
                "photo_checklist_file": f"07_reports/{FieldSurveyPackageService.PHOTO_CHECKLIST_NAME}",
                "mobile_guide_file": f"07_reports/{FieldSurveyPackageService.MOBILE_GUIDE_NAME}",
                "mobile_guide_has_external_dependencies": False,
                "mobile_guide_has_embedded_map_snapshot": bool(map_snapshot_bytes),
                "photo_type_matching_requires_user_review": True,
            },
            "offline_map": {
                "snapshot_included": bool(map_snapshot_bytes),
                "snapshot_file": "02_maps/FIELD_SURVEY_OVERVIEW.png" if map_snapshot_bytes else "",
                "embedded_in_mobile_guide": bool(map_snapshot_bytes),
                "width_px": map_status.get("width_px", 0),
                "height_px": map_status.get("height_px", 0),
                "byte_count": map_status.get("byte_count", 0),
                "omission_reason": map_status.get("reason", "") if not map_snapshot_bytes else "",
                "is_static_capture": True,
                "latest_traffic_is_not_guaranteed": True,
            },
            "spatial_baselines": len(getattr(state, "spatial_baselines", [])),
            "note": "프로젝트 파일·CSV·지도/경로·공간분석·건축HUB·사진 사본을 포함한 현장조사 전달 패키지",
        }
        atomic_write_json(manifest_path, manifest, keep_previous=False)

        safe_name = ascii_slug(project_name, "Sunrise_Finder_Field_Survey")
        zip_path = workspace.parent / f"{safe_name}_FIELD_SURVEY_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        if zip_path.exists():
            zip_path.unlink()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for file_path in sorted(workspace.rglob("*")):
                if file_path.is_file():
                    archive.write(file_path, file_path.relative_to(workspace.parent))

        result = {
            **outputs,
            "field_manifest": manifest_path,
            "photo_evidence": evidence_path,
            "team_visit_order": visit_order_path,
            "photo_checklist": photo_checklist_path,
            "mobile_guide": mobile_guide_path,
            "field_zip": zip_path,
        }
        if map_snapshot_copy is not None:
            result["map_snapshot"] = map_snapshot_copy
        return result


__all__ = ["FieldSurveyPackageService"]

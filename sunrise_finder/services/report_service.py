# -*- coding: utf-8 -*-
"""Sunrise Finder 보고서/산출물 생성 서비스.

v1.0.0에서는 현장조사 프로젝트 상태를 HTML/Markdown 요약 보고서와
지도 스냅샷, CSV 패키지, manifest로 묶어 보고서 산출물 폴더로 저장한다.
이 서비스는 외부 API 호출 없이 현재 프로그램 상태만 사용하므로, 현장조사
완료 후 근거자료 정리에 안전하게 사용할 수 있다.
"""
from __future__ import annotations

import csv
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from ..constants import (
    APP_NAME, APP_VERSION, APP_FILE_BASENAME, SPATIAL_ANALYSIS_REVIEW_NOTICE,
)
from ..models import FieldSurveyState, RoutePlan
from ..utils.paths import now_file_stamp
from ..utils.ascii_names import ascii_copy_name, ascii_slug
from .export_service import ExportService
from .spatial_review_priority import SpatialReviewPriorityService
from .eia_spatial_presets import ANALYSIS_MODE_LABELS


def _safe_filename(value: str) -> str:
    return ascii_slug(value, "Sunrise_Finder_Report")


def _h(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _int_or_zero(value: Any) -> int:
    try:
        return int(float(str(value).replace(",", "")))
    except Exception:
        return 0


def _fmt_distance(value: Any) -> str:
    meters = _int_or_zero(value)
    if meters <= 0:
        return "-"
    if meters >= 1000:
        return f"{meters / 1000:.1f} km"
    return f"{meters} m"


def _fmt_duration(value: Any) -> str:
    seconds = _int_or_zero(value)
    if seconds <= 0:
        return "-"
    minutes = round(seconds / 60)
    hours, mins = divmod(minutes, 60)
    return f"{hours}시간 {mins}분" if hours else f"{mins}분"


def _first_existing_image(path: Path | str | None) -> str:
    if not path:
        return ""
    try:
        p = Path(path)
        return str(p) if p.exists() and p.is_file() else ""
    except Exception:
        return ""


def _spatial_profile_rows(state: FieldSurveyState) -> list[list[str]]:
    profile = getattr(state, "spatial_analysis_profile", None)
    notice = str(getattr(profile, "review_notice", "") or SPATIAL_ANALYSIS_REVIEW_NOTICE)
    if profile is None or not profile.analysis_mode or profile.preset_id == "unrecorded":
        return [["분석조건", "분석조건 미기록"], ["법적 검토 안내", notice]]

    selected_names = {str(layer.code): str(layer.name or layer.code) for layer in state.vworld_layers}
    selected_codes = list(profile.selected_layer_codes or [])
    selected = [
        f"{selected_names.get(str(code), str(code))} ({code})" for code in selected_codes
    ]
    style_codes = profile.map_style_codes or {}
    styles = [
        f"{selected_names.get(str(code), str(code))}: {style_codes.get(str(code)) or '기본 스타일'}"
        for code in selected_codes
    ]
    distance = (
        f"{float(profile.buffer_distance_m):g}m (사용자 검토 시작값, 법정 기준 아님)"
        if float(profile.buffer_distance_m or 0) > 0 else "미기록"
    )
    limit = str(int(profile.max_features_per_layer)) if int(profile.max_features_per_layer or 0) > 0 else "미기록"
    return [
        ["분석 프리셋", str(profile.preset_name or "사용자 설정")],
        ["사업구간 레이어", str(profile.source_layer_id or "미기록")],
        ["분석 범위", ANALYSIS_MODE_LABELS.get(profile.analysis_mode, profile.analysis_mode)],
        ["검토 시작거리(m)", distance],
        ["레이어당 최대 조회(건)", limit],
        ["선택 VWorld 레이어", "; ".join(selected) or "없음"],
        ["WMS 스타일 코드", "; ".join(styles) or "없음"],
        ["결과 필드", ", ".join(profile.result_fields or []) or "기본 공간분석 필드"],
        ["WMS 스타일 정책", str(profile.map_style_policy or "미기록")],
        ["산출 형식", str(profile.report_format or "미기록")],
        ["법적 검토 안내", notice],
    ]


class ReportService:
    """현장조사 요약 보고서와 보고서 패키지를 생성한다."""

    MAX_CONTACT_SHEET_PHOTOS = 120

    @classmethod
    def _photo_contact_sheet(cls, state: FieldSurveyState, point_names: dict[int, str]) -> str:
        if not state.photos:
            return ""
        try:
            from .photo_metadata_service import PhotoMetadataService
        except Exception:
            PhotoMetadataService = None
        cards: list[str] = []
        selected = state.photos[:cls.MAX_CONTACT_SHEET_PHOTOS]
        for photo in selected:
            image_uri = ""
            if PhotoMetadataService is not None:
                image_uri = PhotoMetadataService.thumbnail_data_uri(photo, (240, 180))
            image_html = (
                f'<img src="{_h(image_uri)}" alt="{_h(photo.file_name)}" loading="lazy">'
                if image_uri else '<div class="photo-empty">미리보기 없음</div>'
            )
            try:
                point_name = point_names.get(int(photo.linked_point_id or 0), "미연결")
            except (TypeError, ValueError):
                point_name = "미연결"
            cards.append(
                '<figure class="photo-card">'
                f'{image_html}<figcaption><b>{_h(photo.file_name or photo.photo_id)}</b>'
                f'<span>{_h(photo.evidence_type or "미분류")} · {_h(point_name)}</span>'
                f'<small>{_h(photo.captured_at or "촬영시각 미기록")}</small></figcaption></figure>'
            )
        omitted = max(0, len(state.photos) - len(selected))
        note = "사진 미리보기는 오프라인 표시용으로 보고서에 포함됩니다. 증거유형과 사진 내용은 담당자가 확인해야 합니다."
        if omitted:
            note += f" 목록이 커서 연락처 시트에는 {len(selected)}건만 표시하고, 나머지 {omitted}건은 아래 메타데이터 표에서 확인합니다."
        return (
            '<section><h2>10. 현장사진 증거대지</h2>'
            f'<p class="note">{_h(note)}</p><div class="photo-grid">{"".join(cards)}</div></section>'
        )

    @staticmethod
    def state_counts(state: FieldSurveyState) -> dict[str, int]:
        return {
            "조사지점": len(state.points),
            "사업구간·오버레이": len(state.overlays),
            "VWorld 검토레이어": len(state.vworld_layers),
            "공간분석 결과": len(state.spatial_results),
            "지도마커": len(state.markers),
            "경로계획": len(state.routes),
            "분석팀": len(state.team_summaries),
            "경로 제약·시간 추정 기록": len(state.route_constraint_findings),
            "건축HUB 기본정보": len(state.building_registers),
            "현장사진": len(state.photos),
        }

    @staticmethod
    def route_totals(routes: Iterable[RoutePlan]) -> dict[str, int]:
        distance = 0
        duration = 0
        toll = 0
        success = 0
        total = 0
        for route in routes:
            total += 1
            distance += _int_or_zero(route.total_distance_m)
            duration += _int_or_zero(route.total_duration_sec)
            toll += _int_or_zero(route.toll_cost)
            if "성공" in str(route.status):
                success += 1
        return {"total": total, "success": success, "distance_m": distance, "duration_sec": duration, "toll_cost": toll}

    @staticmethod
    def render_html(
        state: FieldSurveyState,
        project_name: str = "",
        memo: str = "",
        map_snapshot_path: Path | str | None = None,
    ) -> str:
        counts = ReportService.state_counts(state)
        totals = ReportService.route_totals(state.routes)
        created = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        snapshot = _first_existing_image(map_snapshot_path)
        snapshot_html = ""
        if snapshot:
            snap_name = Path(snapshot).name
            snapshot_html = f'<section><h2>지도 스냅샷</h2><img class="mapshot" src="../maps/{_h(snap_name)}" alt="지도 스냅샷"></section>'

        def table(headers: list[str], rows: list[list[Any]]) -> str:
            head = "".join(f"<th>{_h(x)}</th>" for x in headers)
            body = "".join("<tr>" + "".join(f"<td>{_h(c)}</td>" for c in row) + "</tr>" for row in rows)
            if not body:
                body = f"<tr><td colspan='{len(headers)}' class='empty'>자료 없음</td></tr>"
            return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"

        point_rows = [[p.point_id, p.name, p.address(), p.x, p.y, p.tm_x, p.tm_y, f"{p.tm_zone} ({p.tm_crs})" if p.tm_zone and p.tm_crs else (p.tm_zone or p.tm_crs), p.source_api, p.confidence_score, p.review_required] for p in state.points]
        marker_rows = [[m.point_id, m.name, m.team, m.role, m.x, m.y, "Y" if m.visible else "N", m.memo] for m in state.markers]
        team_rows = [[s.team, s.marker_count, s.start, s.end, s.waypoint_count, _fmt_distance(s.total_distance_m), _fmt_duration(s.total_duration_sec), s.toll_cost, s.status] for s in state.team_summaries]
        route_rows = [[r.route_id, r.team, r.route_option, r.start, " → ".join(r.waypoints), r.end, _fmt_distance(r.total_distance_m), _fmt_duration(r.total_duration_sec), r.toll_cost, r.status, r.optimization_method] for r in state.routes]
        building_rows = [[b.point_id, b.input_address, b.building_name, b.main_purpose, b.gross_area, b.ground_floor_count, b.underground_floor_count, b.sewage_treatment_info, b.status] for b in state.building_registers]
        overlay_rows = [[o.name, o.analysis_role, o.source_format, o.coordinate_system_used, o.feature_count, o.buffer_distance_m, "Y" if o.visible else "N"] for o in state.overlays]
        spatial_rows = [
            [
                r.vworld_layer_name, r.feature_name, r.relation, f"{r.distance_m:.1f}",
                f"{r.intersection_area_sqm:.1f}", "Y" if r.added_to_points else "N",
                r.status,
                SpatialReviewPriorityService.assess(r).label,
                SpatialReviewPriorityService.assess(r).review_status,
            ]
            for r in state.spatial_results
        ]
        spatial_profile_rows = _spatial_profile_rows(state)
        constraint_rows = [finding.to_row() for finding in state.route_constraint_findings]
        constraint_headers = ["기록시각", "평가단계", "팀", "경로ID", "제약항목", "실제값", "제한값", "단위", "검토내용", "상세"]
        point_names = {int(p.point_id): (p.name or f"지점 {p.point_id}") for p in state.points}
        photo_rows = [[p.file_name, point_names.get(int(p.linked_point_id or 0), ""), p.captured_at, p.longitude, p.latitude, p.altitude_m, p.direction_deg, p.camera_label(), p.location_source, p.gps_status, p.status, p.memo, p.evidence_type or "미분류"] for p in state.photos]
        contact_sheet_html = ReportService._photo_contact_sheet(state, point_names)

        count_cards = "".join(f"<div class='card'><b>{_h(k)}</b><span>{v}건</span></div>" for k, v in counts.items())
        return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>{_h(project_name or 'Sunrise Finder 현장조사 요약')}</title>
<style>
body {{ font-family: 'Malgun Gothic', Arial, sans-serif; margin: 24px; color: #172033; background: #f7f9fc; }}
header {{ padding: 20px 24px; background: linear-gradient(135deg, #0f2742, #1e6091); color: white; border-radius: 14px; }}
h1 {{ margin: 0 0 8px 0; }}
.meta {{ opacity: .92; line-height: 1.7; }}
section {{ background: white; margin: 18px 0; padding: 18px; border-radius: 14px; box-shadow: 0 2px 10px rgba(15,39,66,.08); }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 12px; }}
.card {{ background: #fff7ed; border-left: 5px solid #f97316; padding: 12px; border-radius: 10px; }}
.card b {{ display:block; color:#0f2742; }} .card span {{ font-size: 24px; color:#f97316; font-weight:700; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th {{ background: #0f2742; color: white; padding: 8px; text-align: left; }}
td {{ border-bottom: 1px solid #e5e7eb; padding: 7px; vertical-align: top; }}
tr:nth-child(even) td {{ background: #f8fafc; }}
.empty {{ color:#64748b; text-align:center; padding: 18px; }}
.mapshot {{ max-width: 100%; border: 1px solid #d1d5db; border-radius: 12px; }}
.photo-grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(190px,1fr)); gap:12px; }}
.photo-card {{ margin:0; border:1px solid #dbe3ec; border-radius:10px; overflow:hidden; background:#fff; }}
.photo-card img {{ display:block; width:100%; height:145px; object-fit:contain; background:#f1f5f9; }}
.photo-empty {{ height:145px; display:grid; place-items:center; background:#f1f5f9; color:#64748b; }}
.photo-card figcaption {{ display:grid; gap:4px; padding:9px; overflow-wrap:anywhere; }}
.photo-card figcaption span,.photo-card figcaption small {{ color:#475569; }}
.note {{ background: #eff6ff; border-left: 5px solid #2563eb; padding: 12px; border-radius: 10px; }}
footer {{ color:#64748b; font-size: 12px; margin-top: 20px; }}
</style>
</head>
<body>
<header>
<h1>{_h(project_name or 'Sunrise Finder 현장조사 요약')}</h1>
<div class="meta">{_h(APP_NAME)} v{_h(APP_VERSION)} · 생성일시 {created}<br>메모: {_h(memo)}</div>
</header>
<section><h2>1. 전체 요약</h2><div class="cards">{count_cards}</div>
<p class="note">경로 성공 {totals['success']}/{totals['total']}건 · 총거리 {_fmt_distance(totals['distance_m'])} · 예상시간 {_fmt_duration(totals['duration_sec'])} · 통행료 {totals['toll_cost']}원</p></section>
{snapshot_html}
<section><h2>2. 사업구간·버퍼·오버레이</h2>{table(['레이어','역할','형식','좌표계','형상수','버퍼거리(m)','표시'], overlay_rows)}</section>
<section><h2>3. VWorld 공간분석 결과</h2><p class="note">검토 우선순위는 확인 순서를 돕는 참고정보입니다. 법적·최종 판정은 담당자가 확인해야 합니다.</p>{table(['레이어','대상명','판정','사업구간 거리(m)','교차면적(㎡)','조사지점 등록','상태','검토 우선순위','최종 확인'], spatial_rows)}</section>
<section><h2>공간분석 조건 및 법적 검토 안내</h2>{table(['항목','기록값'], spatial_profile_rows)}</section>
<section><h2>4. 조사지점</h2>{table(['ID','지점명','주소','경도(WGS84)','위도(WGS84)','TM X','TM Y','TM 원점/좌표계','검색엔진','신뢰도','검토필요'], point_rows)}</section>
<section><h2>5. 지도 마커·팀 배정</h2>{table(['ID','지점명','팀','역할','경도','위도','표시','메모'], marker_rows)}</section>
<section><h2>6. 팀별 경로 비교</h2>{table(['팀','지점수','시점','종점','경유지수','총거리','예상시간','통행료','상태'], team_rows)}</section>
<section><h2>7. 경로계획</h2>{table(['경로ID','팀','옵션','시점','경유지','종점','총거리','예상시간','통행료','상태','최적화'], route_rows)}</section>
<section><h2>경로 제약조건·조사시간 추정</h2><p class="note">이동시간은 경로 공급자 응답을 사용합니다. 총 작업시간은 담당자가 입력한 지점당 평균 조사시간을 활성 지점 수에 곱해 더한 계획 추정치이며, 대기·휴식·현장 변동은 포함하지 않습니다. 기록이 없으면 미평가·제한 미설정 또는 기준 이내일 수 있습니다.</p>{table(constraint_headers, constraint_rows)}</section>
<section><h2>8. 건축HUB 기본정보</h2>{table(['지점ID','입력주소','건물명','주용도','연면적','지상층','지하층','오수처리시설','상태'], building_rows)}</section>
<section><h2>9. 현장사진 메타데이터</h2>{table(['파일명','연결지점','촬영시각','경도','위도','고도(m)','방향(°)','카메라','위치출처','GPS상태','처리상태','메모','증거유형'], photo_rows)}</section>
{contact_sheet_html}
<footer>이 보고서는 Sunrise Finder 프로젝트 상태와 공개 API 조회 결과를 기준으로 생성된 업무용 요약자료입니다.</footer>
</body>
</html>"""

    @staticmethod
    def render_markdown(state: FieldSurveyState, project_name: str = "", memo: str = "") -> str:
        counts = ReportService.state_counts(state)
        totals = ReportService.route_totals(state.routes)
        lines = [
            f"# {project_name or 'Sunrise Finder 현장조사 요약'}",
            "",
            f"- 앱: {APP_NAME} v{APP_VERSION}",
            f"- 생성일시: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"- 메모: {memo}",
            "",
            "## 전체 건수",
        ]
        for k, v in counts.items():
            lines.append(f"- {k}: {v}건")
        lines.extend([
            "",
            "## 경로 요약",
            f"- 성공 경로: {totals['success']}/{totals['total']}건",
            f"- 총거리: {_fmt_distance(totals['distance_m'])}",
            f"- 예상시간: {_fmt_duration(totals['duration_sec'])}",
            f"- 통행료: {totals['toll_cost']}원",
            "",
            "## 공간분석 요약",
            f"- 사업구간·오버레이: {len(state.overlays)}건",
            f"- 선택 VWorld 레이어: {len(state.vworld_layers)}건",
            f"- 공간분석 결과: {len(state.spatial_results)}건",
            f"- 직접 교차: {sum(1 for r in state.spatial_results if r.relation == '사업구간 직접 교차')}건",
            f"- 버퍼 포함·교차: {sum(1 for r in state.spatial_results if '버퍼' in r.relation and r.relation != '버퍼 외부')}건",
            "",
            "## 공간분석 조건 및 법적 검토 안내",
        ])
        for key, value in _spatial_profile_rows(state):
            lines.append(f"- {key}: {value}")
        lines.extend([
            "",
            "## 경로 제약조건·조사시간 추정",
        ])
        if state.route_constraint_findings:
            lines.append("| 기록시각 | 평가단계 | 팀 | 경로ID | 항목 | 실제값 | 제한값 | 단위 | 검토내용 | 상세 |")
            lines.append("|---|---|---|---|---|---:|---:|---|---|---|")
            for finding in state.route_constraint_findings:
                cells = [str(value).replace("|", "\\|").replace("\n", " ") for value in finding.to_row()]
                lines.append("| " + " | ".join(cells) + " |")
        else:
            lines.append("- 위반 기록 없음 (제약 미평가, 제한 미설정 또는 기준 이내일 수 있음)")
        lines.extend([
            "",
            "## 팀별 요약",
        ])
        if not state.team_summaries:
            lines.append("- 팀별 비교표 없음")
        for s in state.team_summaries:
            lines.append(f"- {s.team}: 지점 {s.marker_count}건, 경유지 {s.waypoint_count}건, {_fmt_distance(s.total_distance_m)}, {_fmt_duration(s.total_duration_sec)}, 상태 {s.status}")
        lines.extend(["", "## 현장사진", f"- 전체 사진: {len(state.photos)}건", f"- GPS 위치 확인: {sum(1 for p in state.photos if p.has_gps())}건"])
        for photo in state.photos:
            loc = f"{photo.latitude}, {photo.longitude}" if photo.has_gps() else "위치정보 없음"
            lines.append(f"- {photo.file_name}: 증거유형 {photo.evidence_type or '미분류'} / {photo.captured_at or '-'} / {loc} / {photo.camera_label() or '-'} / {photo.status}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def write_html_report(path: Path, state: FieldSurveyState, project_name: str = "", memo: str = "", map_snapshot_path: Path | str | None = None) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(ReportService.render_html(state, project_name, memo, map_snapshot_path), encoding="utf-8")
        return path

    @staticmethod
    def write_markdown_report(path: Path, state: FieldSurveyState, project_name: str = "", memo: str = "") -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(ReportService.render_markdown(state, project_name, memo), encoding="utf-8")
        return path

    @staticmethod
    def write_team_snapshot_plan(path: Path, state: FieldSurveyState) -> Path:
        """팀별 지도 스냅샷 촬영 체크리스트 CSV를 생성한다.

        실제 지도 이미지는 GUI의 지도 탭 렌더링 상태가 필요하므로, v1.0.0에서는
        overview PNG와 함께 팀별 촬영 체크리스트를 생성해 보고서 폴더에 남긴다.
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        teams = sorted({m.team or "01팀" for m in state.markers}) or ["01팀"]
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["팀", "마커수", "시점", "종점", "경유지목록", "권장스냅샷파일명"])
            for team in teams:
                markers = [m for m in state.markers if (m.team or "01팀") == team and m.visible]
                start = next((m.name for m in markers if m.role == "시점"), "")
                end = next((m.name for m in markers if m.role == "종점"), "")
                waypoints = " | ".join(m.name for m in markers if m.role == "경유지")
                team_digits = "".join(ch for ch in team if ch.isdigit()) or "01"
                writer.writerow([team, len(markers), start, end, waypoints, f"map_team_{int(team_digits):02d}.png"])
        return path

    @staticmethod
    def export_report_package(
        root_folder: Path,
        state: FieldSurveyState,
        project_name: str = "",
        memo: str = "",
        map_snapshot_path: Path | str | None = None,
    ) -> dict[str, Path]:
        root_folder = Path(root_folder)
        safe_name = _safe_filename(project_name or "Sunrise_Finder_Report")
        package = root_folder / f"{safe_name}_report_{now_file_stamp()}"
        folders = {
            "package": package,
            "reports": package / "reports",
            "csv": package / "csv",
            "maps": package / "maps",
            "logs": package / "logs",
        }
        for folder in folders.values():
            folder.mkdir(parents=True, exist_ok=True)

        snapshot_out = None
        snapshot_src = _first_existing_image(map_snapshot_path)
        if snapshot_src:
            src = Path(snapshot_src)
            snapshot_out = folders["maps"] / ascii_copy_name(src, "Map_Snapshot")
            try:
                snapshot_out.write_bytes(src.read_bytes())
            except Exception:
                snapshot_out = None

        html_path = folders["reports"] / f"{safe_name}_FIELD_SURVEY_SUMMARY.html"
        md_path = folders["reports"] / f"{safe_name}_FIELD_SURVEY_SUMMARY.md"
        checklist_path = folders["reports"] / f"{safe_name}_TEAM_MAP_SNAPSHOT_CHECKLIST.csv"
        ReportService.write_html_report(html_path, state, project_name, memo, snapshot_out)
        ReportService.write_markdown_report(md_path, state, project_name, memo)
        ReportService.write_team_snapshot_plan(checklist_path, state)
        csv_outputs = ExportService.export_all_package(
            folders["csv"],
            f"{APP_FILE_BASENAME}_{safe_name}_{now_file_stamp()}",
            state.points,
            state.markers,
            state.routes,
            state.team_summaries,
            state.building_registers,
            state.overlays,
            state.photos,
            state.vworld_layers,
            state.spatial_results,
            state.spatial_analysis_profile,
            route_constraint_findings=state.route_constraint_findings,
        )
        def relative_artifact(path: Path | str | None) -> str:
            if not path:
                return ""
            return Path(path).relative_to(package).as_posix()

        manifest = {
            "app_name": APP_NAME,
            "app_version": APP_VERSION,
            "project_name": project_name,
            "memo": memo,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "counts": ReportService.state_counts(state),
            "route_totals": ReportService.route_totals(state.routes),
            "files": {
                "html_report": relative_artifact(html_path),
                "markdown_report": relative_artifact(md_path),
                "team_snapshot_checklist": relative_artifact(checklist_path),
                "map_snapshot": relative_artifact(snapshot_out),
                "csv_outputs": {key: relative_artifact(path) for key, path in csv_outputs.items()},
            },
        }
        manifest_path = package / "REPORT_MANIFEST.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        outputs = {
            "package": package,
            "html_report": html_path,
            "markdown_report": md_path,
            "team_snapshot_checklist": checklist_path,
            "manifest": manifest_path,
        }
        if snapshot_out:
            outputs["map_snapshot"] = snapshot_out
        outputs.update({f"csv_{k}": v for k, v in csv_outputs.items()})
        return outputs

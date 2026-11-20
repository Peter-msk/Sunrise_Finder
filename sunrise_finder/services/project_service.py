# -*- coding: utf-8 -*-
"""Sunrise Finder 프로젝트 저장/불러오기 및 작업폴더 패키징 서비스."""
from __future__ import annotations

import json
import shutil
import zipfile
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Type, TypeVar

from ..constants import APP_NAME, APP_VERSION, APP_FILE_BASENAME
from ..models import (
    BuildingRegister,
    FieldSurveyState,
    MapMarker,
    OverlayLayer,
    PhotoRecord,
    RoutePlan,
    RouteConstraintProfile,
    SurveyPoint,
    TeamRouteSummary,
    SpatialAnalysisResult,
    SpatialBaselineSnapshot,
    ProjectBaselineSnapshot,
    SpatialAnalysisProfile,
    VWorldLayerSelection,
    RouteConstraintFinding,
)
from ..utils.paths import now_file_stamp
from ..utils.ascii_names import ascii_copy_name, ascii_slug
from .export_service import ExportService
from .report_service import ReportService
from .photo_workflow_service import PhotoWorkflowService
from .atomic_io import atomic_write_json, atomic_write_text, valid_json
from .errors import ProjectStorageError
from .logging_service import get_logger

logger = get_logger("project_service")

PROJECT_FILE_SUFFIX = ".sfp.json"
PROJECT_SCHEMA_VERSION = "1.9"

T = TypeVar("T")


def _safe_filename(value: str) -> str:
    return ascii_slug(value, "Sunrise_Finder_Project")


def _dataclass_from_dict(cls: Type[T], data: dict[str, Any]) -> T:
    allowed = {f.name for f in fields(cls)}
    kwargs = {k: v for k, v in (data or {}).items() if k in allowed}
    return cls(**kwargs)  # type: ignore[arg-type]


def state_counts(state: FieldSurveyState) -> dict[str, int]:
    return {
        "points": len(state.points),
        "markers": len(state.markers),
        "routes": len(state.routes),
        "team_summaries": len(state.team_summaries),
        "route_constraint_findings": len(getattr(state, "route_constraint_findings", [])),
        "building_registers": len(state.building_registers),
        "overlays": len(state.overlays),
        "vworld_layers": len(state.vworld_layers),
        "spatial_results": len(state.spatial_results),
        "spatial_baselines": len(getattr(state, "spatial_baselines", [])),
        "project_baselines": len(getattr(state, "project_baselines", [])),
        "spatial_markers": len(getattr(state, "spatial_marker_ids", [])),
        "photos": len(state.photos),
        "api_usage_events": len(getattr(state, "api_usage_log", [])),
    }


class ProjectService:
    """현장조사 프로젝트 상태를 재사용 가능한 파일/폴더로 저장한다."""

    @staticmethod
    def state_to_payload(state: FieldSurveyState, project_name: str = "", memo: str = "") -> dict[str, Any]:
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        # Legacy projects may not yet contain file identity fields. Enrich only
        # existing originals; missing files remain untouched for the relink workflow.
        for photo in state.photos:
            try:
                PhotoWorkflowService.enrich_file_identity(photo)
            except Exception as exc:
                logger.debug("사진 identity 보강 건너뜀: %s", type(exc).__name__)
        return {
            "metadata": {
                "app_name": APP_NAME,
                "app_version": APP_VERSION,
                "schema_version": PROJECT_SCHEMA_VERSION,
                "project_name": project_name or f"Sunrise Finder Project {now_file_stamp()}",
                "memo": memo or "",
                "created_at": created_at,
                "updated_at": created_at,
                "counts": state_counts(state),
            },
            "data": {
                "points": [asdict(x) for x in state.points],
                "markers": [asdict(x) for x in state.markers],
                "routes": [asdict(x) for x in state.routes],
                "team_summaries": [asdict(x) for x in state.team_summaries],
                "route_constraints": asdict(state.route_constraints),
                "route_constraint_findings": [asdict(x) for x in getattr(state, "route_constraint_findings", [])],
                "building_registers": [asdict(x) for x in state.building_registers],
                "overlays": [asdict(x) for x in state.overlays],
                "vworld_layers": [asdict(x) for x in state.vworld_layers],
                "spatial_analysis_profile": asdict(state.spatial_analysis_profile),
                "spatial_results": [asdict(x) for x in state.spatial_results],
                "spatial_baselines": [asdict(x) for x in getattr(state, "spatial_baselines", [])],
                "project_baselines": [asdict(x) for x in getattr(state, "project_baselines", [])],
                "spatial_marker_ids": [int(x) for x in getattr(state, "spatial_marker_ids", [])],
                "photos": [asdict(x) for x in state.photos],
                "api_usage_log": list(getattr(state, "api_usage_log", [])),
            },
        }

    @staticmethod
    def save_project(path: Path, state: FieldSurveyState, project_name: str = "", memo: str = "") -> Path:
        path = Path(path)
        if path.suffix.lower() != ".json" and not str(path).lower().endswith(PROJECT_FILE_SUFFIX):
            path = path.with_suffix(PROJECT_FILE_SUFFIX)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = ProjectService.state_to_payload(state, project_name, memo)
        return atomic_write_json(path, payload, keep_previous=True)

    @staticmethod
    def load_project(path: Path) -> tuple[FieldSurveyState, dict[str, Any]]:
        path = Path(path)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ProjectStorageError(
                f"'{path.name}' 프로젝트 파일을 읽을 수 없습니다.",
                detail=f"{type(exc).__name__}: {exc}", feature="project_load",
            ) from exc
        data = payload.get("data", {})
        state = FieldSurveyState(
            points=[_dataclass_from_dict(SurveyPoint, x) for x in data.get("points", [])],
            markers=[_dataclass_from_dict(MapMarker, x) for x in data.get("markers", [])],
            routes=[_dataclass_from_dict(RoutePlan, x) for x in data.get("routes", [])],
            team_summaries=[_dataclass_from_dict(TeamRouteSummary, x) for x in data.get("team_summaries", [])],
            route_constraints=_dataclass_from_dict(RouteConstraintProfile, data.get("route_constraints", {}) or {}),
            route_constraint_findings=[_dataclass_from_dict(RouteConstraintFinding, x) for x in data.get("route_constraint_findings", [])],
            building_registers=[_dataclass_from_dict(BuildingRegister, x) for x in data.get("building_registers", [])],
            overlays=[_dataclass_from_dict(OverlayLayer, x) for x in data.get("overlays", [])],
            vworld_layers=[_dataclass_from_dict(VWorldLayerSelection, x) for x in data.get("vworld_layers", [])],
            spatial_analysis_profile=_dataclass_from_dict(SpatialAnalysisProfile, data.get("spatial_analysis_profile", {}) or {}),
            spatial_results=[_dataclass_from_dict(SpatialAnalysisResult, x) for x in data.get("spatial_results", [])],
            spatial_baselines=[_dataclass_from_dict(SpatialBaselineSnapshot, x) for x in data.get("spatial_baselines", [])],
            project_baselines=[_dataclass_from_dict(ProjectBaselineSnapshot, x) for x in data.get("project_baselines", [])],
            spatial_marker_ids=[int(x) for x in data.get("spatial_marker_ids", []) if str(x).strip()],
            photos=[_dataclass_from_dict(PhotoRecord, x) for x in data.get("photos", [])],
            api_usage_log=[dict(x) for x in data.get("api_usage_log", []) if isinstance(x, dict)],
        )
        return state, payload.get("metadata", {})

    @staticmethod
    def create_workspace(root_folder: Path, project_name: str) -> dict[str, Path]:
        root_folder = Path(root_folder)
        workspace = root_folder / f"{_safe_filename(project_name)}_{now_file_stamp()}"
        folders = {
            "workspace": workspace,
            "project": workspace / "00_project",
            "csv": workspace / "01_csv",
            "maps": workspace / "02_maps",
            "photos": workspace / "03_photos",
            "routes": workspace / "04_routes",
            "spatial": workspace / "05_spatial_analysis",
            "building_register": workspace / "06_building_hub",
            "reports": workspace / "07_reports",
            "logs": workspace / "99_logs",
        }
        for folder in folders.values():
            folder.mkdir(parents=True, exist_ok=True)
        readme = workspace / "README_WORKSPACE.txt"
        readme.write_text(
            "Sunrise Finder 현장조사 작업폴더\n"
            f"프로젝트명: {project_name}\n"
            f"생성일시: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
            "폴더 구조\n"
            "00_project: Sunrise Finder 프로젝트 파일(.sfp.json)\n"
            "01_csv: 조사지점/마커/경로/건축HUB 자료 CSV\n"
            "02_maps: 지도 이미지 또는 캡처 저장용\n"
            "03_photos: 현장사진 원본 사본 저장용\n"
            "04_routes: 경로 관련 부속자료 저장용\n"
            "05_spatial_analysis: 사업구간·버퍼·VWorld 공간분석 자료 저장용\n"
            "06_building_hub: 건축HUB 공개 API 조회자료 저장용\n"
            "07_reports: HTML 요약보고서·검토 메모·지도스냅샷 체크리스트 저장용\n"
            "99_logs: 실행환경 진단 및 API 오류 로그 저장용\n",
            encoding="utf-8",
        )
        return folders

    @staticmethod
    def export_project_package(root_folder: Path, state: FieldSurveyState, project_name: str, memo: str = "") -> dict[str, Path]:
        folders = ProjectService.create_workspace(root_folder, project_name)
        safe_name = _safe_filename(project_name)
        project_path = folders["project"] / f"{safe_name}.sfp.json"
        ProjectService.save_project(project_path, state, project_name, memo)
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
        copied_photos = []
        for photo in state.photos:
            try:
                src = Path(photo.file_path)
                if src.is_file():
                    dst = folders["photos"] / ascii_copy_name(src, "Photo")
                    if dst.exists() and dst.resolve() != src.resolve():
                        dst = folders["photos"] / f"{ascii_slug(photo.photo_id, 'Photo')}_{ascii_copy_name(src, 'Photo')}"
                    shutil.copy2(src, dst)
                    copied_photos.append(str(dst))
            except Exception:
                pass

        report_html_path = folders["reports"] / f"{safe_name}_FIELD_SURVEY_SUMMARY.html"
        report_md_path = folders["reports"] / f"{safe_name}_FIELD_SURVEY_SUMMARY.md"
        snapshot_plan_path = folders["reports"] / f"{safe_name}_TEAM_MAP_SNAPSHOT_CHECKLIST.csv"
        ReportService.write_html_report(report_html_path, state, project_name, memo)
        ReportService.write_markdown_report(report_md_path, state, project_name, memo)
        ReportService.write_team_snapshot_plan(snapshot_plan_path, state)

        # SQL 질의 가능한 프로젝트 DB. 실패해도 패키지 전체를 막지 않는다.
        sqlite_path = folders["project"] / f"{safe_name}.sqlite3"
        try:
            from ..db.database import ProjectDatabase
            ProjectDatabase(sqlite_path).save_state(state)
        except Exception:
            sqlite_path = None

        manifest_path = folders["workspace"] / "MANIFEST.json"
        workspace_root = folders["workspace"]

        def relative_artifact(path: Path | str | None) -> str:
            if not path:
                return ""
            return Path(path).relative_to(workspace_root).as_posix()

        manifest = {
            "app_name": APP_NAME,
            "app_version": APP_VERSION,
            "schema_version": PROJECT_SCHEMA_VERSION,
            "project_name": project_name,
            "memo": memo,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "counts": state_counts(state),
            "folders": {
                key: ("." if key == "workspace" else relative_artifact(path))
                for key, path in folders.items()
            },
            "files": {
                "project_file": relative_artifact(project_path),
                "project_sqlite": relative_artifact(sqlite_path),
                "csv_outputs": {key: relative_artifact(path) for key, path in csv_outputs.items()},
                "html_report": relative_artifact(report_html_path),
                "markdown_report": relative_artifact(report_md_path),
                "team_snapshot_checklist": relative_artifact(snapshot_plan_path),
                "photo_files": [relative_artifact(path) for path in copied_photos],
            },
        }
        atomic_write_json(manifest_path, manifest, keep_previous=False)
        outputs = {
            "workspace": folders["workspace"],
            "project_file": project_path,
            "manifest": manifest_path,
            "html_report": report_html_path,
            "markdown_report": report_md_path,
            "team_snapshot_checklist": snapshot_plan_path,
        }
        if sqlite_path:
            outputs["project_sqlite"] = sqlite_path
        outputs.update({f"csv_{k}": v for k, v in csv_outputs.items()})
        return outputs


    @staticmethod
    def recovery_candidates(project_path: Path, autosave_root: Path | None = None, project_name: str = "") -> list[dict[str, Any]]:
        """Return valid recovery candidates without mutating the primary project."""
        project_path = Path(project_path)
        candidates: list[Path] = []
        previous = project_path.with_name(project_path.name + ".previous")
        if previous.exists():
            candidates.append(previous)
        root = Path(autosave_root) if autosave_root else project_path.parent
        autosave_dir = root / "autosave"
        safe_name = _safe_filename(project_name or project_path.name.removesuffix(PROJECT_FILE_SUFFIX))
        if autosave_dir.exists():
            candidates.extend(sorted(autosave_dir.glob(f"{safe_name}_autosave_*{PROJECT_FILE_SUFFIX}"), key=lambda p: p.stat().st_mtime_ns, reverse=True)[:8])
        primary_mtime = project_path.stat().st_mtime_ns if project_path.exists() else 0
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for candidate in candidates:
            try:
                key = str(candidate.resolve())
                if key in seen or not valid_json(candidate):
                    continue
                seen.add(key)
                rows.append({
                    "path": candidate,
                    "modified_ns": candidate.stat().st_mtime_ns,
                    "newer_than_primary": candidate.stat().st_mtime_ns > primary_mtime,
                    "kind": "previous" if candidate.name.endswith(".previous") else "autosave",
                })
            except OSError:
                continue
        return sorted(rows, key=lambda row: int(row["modified_ns"]), reverse=True)


    @staticmethod
    def autosave_project(root_folder: Path, state: FieldSurveyState, project_name: str, memo: str = "") -> Path:
        """자동저장 전용 프로젝트 파일을 저장한다.

        사용자가 명시적으로 저장한 파일과 구분하기 위해 autosave 폴더에 최신본과
        시각별 사본을 함께 남긴다.
        """
        root_folder = Path(root_folder)
        autosave_dir = root_folder / "autosave"
        autosave_dir.mkdir(parents=True, exist_ok=True)
        safe_name = _safe_filename(project_name or "Sunrise_Finder_Project")
        stamped = autosave_dir / f"{safe_name}_autosave_{now_file_stamp()}{PROJECT_FILE_SUFFIX}"
        latest = autosave_dir / f"{safe_name}_autosave_latest{PROJECT_FILE_SUFFIX}"
        payload = ProjectService.state_to_payload(state, project_name, memo)
        atomic_write_json(latest, payload, keep_previous=True)
        atomic_write_json(stamped, payload, keep_previous=False)
        # 시각별 autosave는 최근 8세대만 유지한다. latest/previous는 별도 보존한다.
        history = sorted(
            (p for p in autosave_dir.glob(f"{safe_name}_autosave_*{PROJECT_FILE_SUFFIX}") if "_latest" not in p.name),
            key=lambda p: p.stat().st_mtime_ns if p.exists() else 0, reverse=True,
        )
        for stale in history[8:]:
            try:
                stale.unlink()
            except OSError:
                logger.debug("오래된 autosave 정리 실패: %s", stale.name)
        return latest

    @staticmethod
    def extract_project_archive(zip_path: Path, destination: Path, *, max_files: int = 10000, max_uncompressed_bytes: int = 2 * 1024 * 1024 * 1024) -> list[Path]:
        """Safely extract a project ZIP and return candidate project JSON files."""
        zip_path = Path(zip_path)
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        root = destination.resolve()
        with zipfile.ZipFile(zip_path) as archive:
            infos = archive.infolist()
            if len(infos) > max_files:
                raise ProjectStorageError("백업 ZIP의 파일 수가 허용 범위를 초과했습니다.", feature="project_import")
            total = 0
            for info in infos:
                name = str(info.filename or "").replace("\\", "/")
                parts = [part for part in name.split("/") if part not in ("", ".")]
                if name.startswith("/") or (parts and ":" in parts[0]) or ".." in parts:
                    raise ProjectStorageError("백업 ZIP에 안전하지 않은 경로가 포함되어 있습니다.", detail=name, feature="project_import")
                # Unix symlink file mode in the ZIP external attributes.
                mode = (int(info.external_attr) >> 16) & 0o170000
                if mode == 0o120000:
                    raise ProjectStorageError("백업 ZIP의 심볼릭 링크는 가져올 수 없습니다.", detail=name, feature="project_import")
                total += max(0, int(info.file_size or 0))
                if total > max_uncompressed_bytes:
                    raise ProjectStorageError("백업 ZIP의 압축 해제 크기가 허용 범위를 초과했습니다.", feature="project_import")
                target = (root / Path(*parts)).resolve() if parts else root
                try:
                    target.relative_to(root)
                except ValueError as exc:
                    raise ProjectStorageError("백업 ZIP의 경로가 작업 폴더 밖을 가리킵니다.", detail=name, feature="project_import") from exc
            archive.extractall(root)
        preferred = sorted(root.rglob(f"*{PROJECT_FILE_SUFFIX}"))
        if preferred:
            return preferred
        return [p for p in sorted(root.rglob("*.json")) if p.is_file()]

    @staticmethod
    def backup_project_zip(root_folder: Path, state: FieldSurveyState, project_name: str, memo: str = "") -> Path:
        """프로젝트 패키지를 만들고 ZIP으로 압축한다."""
        root_folder = Path(root_folder)
        root_folder.mkdir(parents=True, exist_ok=True)
        outputs = ProjectService.export_project_package(root_folder, state, project_name, memo)
        workspace = outputs["workspace"]
        zip_path = workspace.with_suffix(".zip")
        if zip_path.exists():
            zip_path.unlink()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in workspace.rglob("*"):
                if file_path.is_file():
                    zf.write(file_path, file_path.relative_to(workspace.parent))
        return zip_path

    @staticmethod
    def write_workspace_note(path: Path, title: str, body: str) -> Path:
        """작업폴더에 간단한 보고/메모 TXT를 저장한다."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return atomic_write_text(path, f"{title}\n{'=' * len(title)}\n\n{body}\n", keep_previous=True)

    @staticmethod
    def summary_text(state: FieldSurveyState, metadata: dict[str, Any] | None = None) -> str:
        counts = state_counts(state)
        meta = metadata or {}
        return (
            f"프로젝트명: {meta.get('project_name', '')}\n"
            f"앱 버전: {meta.get('app_version', APP_VERSION)}\n"
            f"저장일시: {meta.get('updated_at') or meta.get('created_at', '')}\n"
            f"조사지점: {counts['points']}건\n"
            f"마커: {counts['markers']}건\n"
            f"경로계획: {counts['routes']}건\n"
            f"팀별 비교표: {counts['team_summaries']}건\n"
            f"건축HUB 기본정보: {counts['building_registers']}건\n"
            f"사업구간/오버레이: {counts['overlays']}건\n"
            f"공간분석 결과: {counts['spatial_results']}건\n"
            f"현장사진: {counts['photos']}건\n"
        )

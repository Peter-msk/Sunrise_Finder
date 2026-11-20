# -*- coding: utf-8 -*-
"""Sunrise Finder 사용자 설정 저장소.

화면 동작, 최근 프로젝트, 공지 중복 방지에 필요한 최소 상태만 저장한다.
API 키 원문, 다운로드 URL, 진단 결과는 설정 파일에 저장하지 않는다.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..utils.paths import app_base_dir
from .atomic_io import atomic_write_json

SETTINGS_FILENAME = "Sunrise_Finder_user_settings.json"
MAX_RECENT_PROJECTS = 12


@dataclass
class AppSettings:
    settings_schema_version: int = 4
    recent_projects: list[str] = field(default_factory=list)
    last_workspace: str = ""
    last_project_name: str = ""
    autosave_enabled: bool = False
    autosave_minutes: int = 5
    startup_tab_index: int = 0
    show_startup_guide: bool = True
    guide_seen_version: str = ""
    confirm_exit: bool = True
    lazy_map_loading: bool = True
    compact_ui: bool = True
    auto_check_updates: bool = True
    last_notice_id: str = ""
    last_notice_signature: str = ""
    api_quota_profile: str = "balanced"
    route_analysis_mode: str = "fast"
    api_response_cache_enabled: bool = True
    quota_aware_provider_cascade: bool = True
    naver_route_enabled: bool = False
    route_provider_order: list[str] = field(default_factory=lambda: ["KAKAO_MOBILITY", "NAVER", "TMAP"])
    window_width: int = 1380
    window_height: int = 840
    window_maximized: bool = False


class AppSettingsService:
    @staticmethod
    def settings_path() -> Path:
        return app_base_dir() / SETTINGS_FILENAME

    @staticmethod
    def load() -> AppSettings:
        path = AppSettingsService.settings_path()
        candidates = [path, path.with_name(path.name + ".previous")]
        data: dict[str, Any] | None = None
        for candidate in candidates:
            if not candidate.exists():
                continue
            try:
                loaded = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
                    break
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
        if data is None:
            return AppSettings()
        try:
            schema_version = max(1, int(data.get("settings_schema_version") or 1))
            startup_tab_index = max(0, int(data.get("startup_tab_index") or 0))
            # v1.9.1에서 공간분석 탭이 index 2에 삽입되었다. 구설정은 한 번 이동한다.
            if schema_version < 2 and startup_tab_index >= 2:
                startup_tab_index += 1
            return AppSettings(
                settings_schema_version=4,
                recent_projects=[str(p) for p in data.get("recent_projects", []) if str(p).strip()][:MAX_RECENT_PROJECTS],
                last_workspace=str(data.get("last_workspace") or ""),
                last_project_name=str(data.get("last_project_name") or ""),
                autosave_enabled=bool(data.get("autosave_enabled", False)),
                autosave_minutes=max(1, int(data.get("autosave_minutes") or 5)),
                startup_tab_index=max(0, min(6, startup_tab_index)),
                show_startup_guide=bool(data.get("show_startup_guide", True)),
                guide_seen_version=str(data.get("guide_seen_version") or ""),
                confirm_exit=bool(data.get("confirm_exit", True)),
                lazy_map_loading=bool(data.get("lazy_map_loading", True)),
                compact_ui=bool(data.get("compact_ui", True)),
                auto_check_updates=bool(data.get("auto_check_updates", True)),
                last_notice_id=str(data.get("last_notice_id") or ""),
                last_notice_signature=str(data.get("last_notice_signature") or ""),
                api_quota_profile=(
                    str(data.get("api_quota_profile") or "balanced")
                    if str(data.get("api_quota_profile") or "balanced") in {"saving", "balanced", "full"}
                    else "balanced"
                ),
                route_analysis_mode=(str(data.get("route_analysis_mode") or "fast") if str(data.get("route_analysis_mode") or "fast") in {"fast", "precise", "manual"} else "fast"),
                api_response_cache_enabled=bool(data.get("api_response_cache_enabled", True)),
                quota_aware_provider_cascade=bool(data.get("quota_aware_provider_cascade", True)),
                naver_route_enabled=bool(data.get("naver_route_enabled", False)),
                route_provider_order=[str(x) for x in data.get("route_provider_order", ["KAKAO_MOBILITY", "NAVER", "TMAP"])],
                window_width=max(980, int(data.get("window_width") or 1380)),
                window_height=max(650, int(data.get("window_height") or 840)),
                window_maximized=bool(data.get("window_maximized", False)),
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return AppSettings()

    @staticmethod
    def save(settings: AppSettings) -> Path:
        path = AppSettingsService.settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        settings.settings_schema_version = 4
        payload = asdict(settings)
        payload["recent_projects"] = settings.recent_projects[:MAX_RECENT_PROJECTS]
        # 과거 설정에 남아 있을 수 있는 비표준·민감 필드는 저장하지 않는다.
        for key in ("notice_history", "update_info_url", "notice_info_url", "api_keys", "download_url"):
            payload.pop(key, None)
        return atomic_write_json(path, payload, keep_previous=True)

    @staticmethod
    def add_recent_project(project_path: Path) -> AppSettings:
        settings = AppSettingsService.load()
        value = str(Path(project_path).resolve())
        settings.recent_projects = [value] + [p for p in settings.recent_projects if str(Path(p)) != value]
        settings.recent_projects = settings.recent_projects[:MAX_RECENT_PROJECTS]
        AppSettingsService.save(settings)
        return settings

    @staticmethod
    def set_last_workspace(workspace_path: Path) -> AppSettings:
        settings = AppSettingsService.load()
        settings.last_workspace = str(Path(workspace_path).resolve())
        AppSettingsService.save(settings)
        return settings

    @staticmethod
    def update_autosave(enabled: bool, minutes: int) -> AppSettings:
        settings = AppSettingsService.load()
        settings.autosave_enabled = bool(enabled)
        settings.autosave_minutes = max(1, int(minutes or 5))
        AppSettingsService.save(settings)
        return settings

    @staticmethod
    def mark_guide_seen(version: str) -> AppSettings:
        settings = AppSettingsService.load()
        settings.guide_seen_version = str(version or "")
        AppSettingsService.save(settings)
        return settings

    @staticmethod
    def notice_is_new(notice_id: str, signature: str) -> bool:
        settings = AppSettingsService.load()
        if notice_id:
            return notice_id != settings.last_notice_id
        return bool(signature) and signature != settings.last_notice_signature

    @staticmethod
    def mark_notice_seen(notice_id: str, signature: str) -> AppSettings:
        settings = AppSettingsService.load()
        if notice_id:
            settings.last_notice_id = str(notice_id)
        if signature:
            settings.last_notice_signature = str(signature)
        AppSettingsService.save(settings)
        return settings

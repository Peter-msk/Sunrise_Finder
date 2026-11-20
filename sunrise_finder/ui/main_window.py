# -*- coding: utf-8 -*-
"""Sunrise Finder 메인 윈도우."""
from __future__ import annotations

from typing import Tuple
import os

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox, QTabWidget

from ..constants import APP_TITLE, APP_VERSION
from ..models import FieldSurveyState
from ..security.api_keys import key_status_label, load_api_keys, load_api_key_map
from ..services.activity_log import ActivityLog
from ..services.app_settings_service import AppSettings, AppSettingsService
from ..services.logging_service import get_logger
from ..services.session_recovery import SessionRecovery
from ..services.task_coordinator import task_coordinator
from ..utils.paths import load_app_icon
from .photo_tab import PhotoFieldTab
from .theme import sunrise_finder_stylesheet
from .user_guide import UserGuideDialog
from .workflow_tabs import (
    AddressCoordinateHubTab, BuildingRegisterTab, MapRouteTab, ProjectWorkspaceTab,
    SettingsTab, SpatialAnalysisTab,
)

logger = get_logger("main_window")


class MainWindow(QMainWindow):
    """7단계 현장조사 워크플로를 조립하는 최상위 창.

    지도 WebEngine은 첫 화면이 표시된 뒤 경로지도와 공간지도를 순차적으로
    미리 준비한다. 두 엔진을 동시에 시작하지 않아 시작 피크를 억제하면서도
    2·3번 탭 최초 진입의 렌더링 대기시간을 줄인다.
    """

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(load_app_icon())
        self.setMinimumSize(980, 650)
        self.shared_state = FieldSurveyState()
        self.activity_log = ActivityLog()
        self._previous_session_unclean = SessionRecovery.begin(APP_VERSION)
        self.app_settings = AppSettingsService.load()
        if os.environ.get("SF_UI_TEST_MODE") == "1":
            self.app_settings = AppSettings(
                startup_tab_index=0, show_startup_guide=False, confirm_exit=False,
                lazy_map_loading=True, compact_ui=True, autosave_enabled=False,
                window_width=1380, window_height=840,
            )
        self._load_keys()

        self.tabs = QTabWidget()
        self.tabs.setObjectName("mainWorkflowTabs")
        self.tabs.setDocumentMode(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideRight)
        self.tabs.setAccessibleName("Sunrise Finder 업무 단계")

        # 공유 상태 변경은 여러 탭에서 짧은 간격으로 연속 발생할 수 있다.
        # 숨겨진 탭까지 즉시 다시 그리지 않고 dirty 상태로 기록한 뒤 현재 탭만
        # 75ms coalescing하여 갱신한다. 나머지는 사용자가 해당 탭을 열 때 갱신한다.
        self._refresh_targets: dict[str, object] = {}
        self._dirty_refresh_tabs: set[str] = set()
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(75)
        self._refresh_timer.timeout.connect(self._flush_deferred_refresh)

        self.address_tab = AddressCoordinateHubTab(
            self.get_core_keys, self.shared_state, self.refresh_downstream_tabs, self.activity_log
        )
        self.map_route_tab = MapRouteTab(
            self.shared_state, self.get_kakao_js_key, self.get_route_keys, self.activity_log
        )
        self.spatial_tab = SpatialAnalysisTab(
            self.shared_state, lambda: self.refresh_downstream_tabs(exclude={"spatial"}), self.activity_log,
            get_kakao_js_key_callback=self.get_kakao_js_key,
        )
        self.photo_tab = PhotoFieldTab(
            self.shared_state,
            lambda: self.refresh_downstream_tabs(exclude={"photo"}),
            self.focus_photo_on_route_map,
            self.focus_photo_on_spatial_map,
            self.activity_log,
        )
        self.building_tab = BuildingRegisterTab(self.shared_state, self.get_core_keys, self.activity_log)
        self.project_tab = ProjectWorkspaceTab(
            self.shared_state,
            lambda: self.refresh_downstream_tabs(exclude={"project"}),
            self.save_map_snapshot,
            self.activity_log,
            quality_navigate_callback=self.navigate_quality_target,
        )
        self.settings_tab = SettingsTab(self.key_status_html, self.reload_keys, self.get_all_keys)

        self._refresh_targets = {
            "route": (self.map_route_tab, self.map_route_tab.refresh),
            "spatial": (self.spatial_tab, self.spatial_tab.refresh),
            "photo": (self.photo_tab, self.photo_tab.refresh),
            "building": (self.building_tab, self.building_tab.refresh_building_table),
            "project": (self.project_tab, self.project_tab.refresh),
        }

        tab_specs = [
            (self.address_tab, "1. 주소·좌표 변환", "1. 주소·좌표", "주소·장소·경위도·TM 좌표를 표준화하고 통합 지점을 생성합니다."),
            (self.map_route_tab, "2. 지도·경로 설정", "2. 지도·경로", "조사 지점의 팀과 역할을 정하고 실제 도로 경로를 분석합니다."),
            (self.spatial_tab, "3. 공간분석", "3. 공간분석", "사업구간·버퍼·VWorld 보호 및 용도지역을 독립적으로 검토합니다."),
            (self.photo_tab, "4. 현장사진", "4. 현장사진", "현장사진 GPS·촬영방향·지점 연결을 관리합니다."),
            (self.building_tab, "5. 건축HUB 자료조회", "5. 건축HUB", "공공데이터포털 건축HUB의 제한된 공개 자료를 조회합니다."),
            (self.project_tab, "6. 프로젝트 관리", "6. 프로젝트", "프로젝트 저장·불러오기·백업·보고서를 관리합니다."),
            (self.settings_tab, "7. 설정·도움말", "7. 설정", "기본 설정, 업데이트, 공지사항과 사용설명서를 관리합니다."),
        ]
        self._tab_full_labels = [row[1] for row in tab_specs]
        self._tab_compact_labels = [row[2] for row in tab_specs]
        self._tab_labels_compact = False
        for widget, label, _compact_label, tip in tab_specs:
            index = self.tabs.addTab(widget, label)
            self.tabs.setTabToolTip(index, tip)

        self.tabs.currentChanged.connect(self.on_tab_changed)
        self.settings_tab.settings_applied.connect(self.apply_settings)
        self.setCentralWidget(self.tabs)
        self.apply_settings(self.app_settings, initial=True)
        self._update_tab_labels()
        self.statusBar().showMessage(self.key_status_text())
        QTimer.singleShot(0, self._show_startup_guide_if_needed)
        QTimer.singleShot(1200, self._startup_update_notice_check)
        if not self.app_settings.lazy_map_loading:
            QTimer.singleShot(650, self._prewarm_route_map)
            QTimer.singleShot(1900, self._prewarm_spatial_map)
        if self._previous_session_unclean:
            QTimer.singleShot(250, self._offer_recovery_if_needed)

    def _update_tab_labels(self) -> None:
        """좁은 창·고배율에서 탭명이 겹치지 않도록 자동 축약한다."""
        compact = self.width() < 1180
        if compact == self._tab_labels_compact:
            return
        labels = self._tab_compact_labels if compact else self._tab_full_labels
        for index, label in enumerate(labels):
            self.tabs.setTabText(index, label)
        self._tab_labels_compact = compact

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if hasattr(self, "_tab_full_labels"):
            self._update_tab_labels()

    def apply_settings(self, settings: AppSettings, initial: bool = False) -> None:
        self.app_settings = settings
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(sunrise_finder_stylesheet(compact=settings.compact_ui))
        if initial:
            self.resize(settings.window_width, settings.window_height)
            if settings.window_maximized:
                self.showMaximized()
            self.tabs.setCurrentIndex(max(0, min(self.tabs.count() - 1, settings.startup_tab_index)))
            self.on_tab_changed(self.tabs.currentIndex())
        elif not settings.lazy_map_loading:
            current = self.tabs.currentWidget()
            if current is self.map_route_tab:
                self.map_route_tab.ensure_map_initialized()
            elif current is self.spatial_tab:
                self.spatial_tab.ensure_map_initialized()

    def _startup_update_notice_check(self) -> None:
        """시작 시 조회만 수행하며 다운로드나 교체는 하지 않는다."""
        if os.environ.get("SF_UI_TEST_MODE") == "1":
            return
        self.settings_tab.startup_update_notice_check()

    def _show_startup_guide_if_needed(self) -> None:
        if os.environ.get("SF_UI_TEST_MODE") == "1":
            return
        settings = AppSettingsService.load()
        if settings.show_startup_guide and settings.guide_seen_version != APP_VERSION:
            UserGuideDialog(self, first_run=True).exec()

    def on_tab_changed(self, index: int) -> None:
        """탭 전환 시 dirty UI를 먼저 갱신하고 필요한 무거운 엔진만 초기화한다."""
        current = self.tabs.widget(index)
        project_path = getattr(getattr(self, "project_tab", None), "current_project_path", None)
        SessionRecovery.update_context(tab=self.tabs.tabText(index) if index >= 0 else "", project=project_path or "")
        self._refresh_widget_if_dirty(current)
        if os.environ.get("SF_DISABLE_WEBENGINE") != "1":
            if current is self.map_route_tab:
                self.map_route_tab.notify_map_visible()
            elif current is self.spatial_tab:
                self.spatial_tab.notify_map_visible()
        # 창 크기를 탭마다 강제로 늘리지 않는다. 사용자가 정한 창 크기를 존중하고
        # 내부 분할창·스크롤로 작은 화면에서도 내용이 겹치지 않게 한다.

    def _prewarm_route_map(self) -> None:
        if self.app_settings.lazy_map_loading:
            return
        if os.environ.get("SF_DISABLE_WEBENGINE") == "1" or os.environ.get("SF_UI_TEST_MODE") == "1":
            return
        self.map_route_tab.ensure_map_initialized()

    def _prewarm_spatial_map(self) -> None:
        if self.app_settings.lazy_map_loading:
            return
        if os.environ.get("SF_DISABLE_WEBENGINE") == "1" or os.environ.get("SF_UI_TEST_MODE") == "1":
            return
        # 경로지도가 아직 초기화 중이면 두 WebEngine이 동시에 무거운 초기화를
        # 수행하지 않도록 공간지도를 잠시 뒤로 미룬다.
        if getattr(self.map_route_tab, "_map_initializing", False):
            QTimer.singleShot(650, self._prewarm_spatial_map)
            return
        self.spatial_tab.ensure_map_initialized()

    def _load_keys(self, *, force: bool = False) -> None:
        (
            self.vworld_key,
            self.juso_key,
            self.public_data_key,
            self.kakao_rest_key,
            self.kakao_js_key,
            self.tmap_key,
            self.key_files,
        ) = load_api_keys(force=force)
        self._api_key_map, _extra_files = load_api_key_map(force=force)

    def reload_keys(self) -> None:
        self._load_keys(force=True)
        self.statusBar().showMessage(self.key_status_text())
        self.settings_tab.refresh()
        if self.map_route_tab.is_map_initialized:
            self.map_route_tab.reload_map()
        if self.spatial_tab.is_map_initialized:
            self.spatial_tab.reload_map()

    def get_core_keys(self) -> Tuple[str, str, str, str, str]:
        """주소·좌표·건축HUB 서비스용 키 튜플."""
        self.statusBar().showMessage(self.key_status_text())
        return self.vworld_key, self.juso_key, self.public_data_key, self.kakao_rest_key, self.tmap_key

    def get_kakao_js_key(self) -> str:
        self.statusBar().showMessage(self.key_status_text())
        return self.kakao_js_key

    def get_tmap_key(self) -> str:
        self.statusBar().showMessage(self.key_status_text())
        return self.tmap_key

    def get_route_keys(self) -> dict[str, object]:
        """자동 경로 공급자 체인용 키. NAVER는 결제정책 확인 전 비활성이다."""
        return {
            "KAKAO_REST_API_KEY": self.kakao_rest_key,
            "NAVER_MAPS_API_KEY_ID": self._api_key_map.get("NAVER_MAPS_API_KEY_ID", ""),
            "NAVER_MAPS_API_KEY": self._api_key_map.get("NAVER_MAPS_API_KEY", ""),
            # NAVER Directions는 인증·결제정책 확인 전 코드만 보존하고 호출하지 않는다.
            "NAVER_ROUTE_ENABLED": False,
            "TMAP_APP_KEY": self.tmap_key,
        }

    def get_all_keys(self) -> dict[str, str]:
        """진단 Worker 전용 키 맵. 호출 결과를 UI나 로그에 출력하지 않는다."""
        return {
            "VWORLD_API_KEY": self.vworld_key,
            "VWORLD_API_DOMAIN": self._api_key_map.get("VWORLD_API_DOMAIN", ""),
            "JUSO_API_KEY": self.juso_key,
            "PUBLIC_DATA_API_KEY": self.public_data_key,
            "KAKAO_REST_API_KEY": self.kakao_rest_key,
            "KAKAO_JS_KEY": self.kakao_js_key,
            "NAVER_MAPS_API_KEY_ID": self._api_key_map.get("NAVER_MAPS_API_KEY_ID", ""),
            "NAVER_MAPS_API_KEY": self._api_key_map.get("NAVER_MAPS_API_KEY", ""),
            "TMAP_APP_KEY": self.tmap_key,
        }

    def refresh_downstream_tabs(self, exclude: set[str] | None = None) -> None:
        """공유 상태 변경을 coalesce하고 숨겨진 탭의 불필요한 즉시 렌더링을 피한다.

        데이터 자체는 이미 shared_state에 반영되어 있다. 이 메서드는 화면 projection만
        dirty로 표시한다. 현재 보이는 downstream 탭은 짧게 합쳐 한 번 갱신하고,
        숨겨진 탭은 사용자가 진입할 때 최신 상태로 갱신한다.
        """
        excluded = set(exclude or ())
        self._dirty_refresh_tabs.update(set(self._refresh_targets) - excluded)
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()
        self._update_shared_state_status()

    def _update_shared_state_status(self, failed: list[str] | None = None) -> None:
        summary = (
            f"통합 지점 {len(self.shared_state.points)}건 | 마커 {len(self.shared_state.markers)}건 | "
            f"공간결과 {len(self.shared_state.spatial_results)}건 | 현장사진 {len(self.shared_state.photos)}건 | "
            f"건축HUB {len(self.shared_state.building_registers)}건"
        )
        if failed:
            summary += " | 일부 갱신 실패: " + ", ".join(failed)
        self.statusBar().showMessage(summary)

    def _refresh_widget_if_dirty(self, widget) -> None:
        failed: list[str] = []
        for key, (target_widget, func) in self._refresh_targets.items():
            if target_widget is not widget or key not in self._dirty_refresh_tabs:
                continue
            try:
                func()
                self._dirty_refresh_tabs.discard(key)
            except Exception:
                failed.append(key)
                logger.exception("공유 상태 지연 갱신 실패: %s", key)
        if failed:
            self._update_shared_state_status(failed)

    def _flush_deferred_refresh(self) -> None:
        # 보이는 화면만 갱신한다. 숨겨진 화면은 dirty 상태를 유지하여 탭 진입 시 갱신.
        self._refresh_widget_if_dirty(self.tabs.currentWidget())

    def focus_photo_on_route_map(self, photo_id: str) -> None:
        self.tabs.setCurrentWidget(self.map_route_tab)
        self.map_route_tab.ensure_map_initialized()
        self.map_route_tab.focus_photo(photo_id)

    def focus_photo_on_spatial_map(self, photo_id: str) -> None:
        self.tabs.setCurrentWidget(self.spatial_tab)
        self.spatial_tab.ensure_map_initialized()
        self.spatial_tab.focus_photo(photo_id)

    def _offer_recovery_if_needed(self) -> None:
        if os.environ.get("SF_UI_TEST_MODE") == "1":
            return
        try:
            self.project_tab.offer_recovery_candidates()
        except Exception:
            logger.exception("비정상 종료 복구 후보 확인 실패")

    def navigate_quality_target(self, target: str, item_id: str = "") -> None:
        """Move a quality finding to its owning workflow; focus a row when supported."""
        mapping = {
            "address": self.address_tab,
            "map": self.map_route_tab,
            "spatial": self.spatial_tab,
            "photo": self.photo_tab,
            "building": self.building_tab,
            "project": self.project_tab,
        }
        widget = mapping.get(str(target), self.project_tab)
        self.tabs.setCurrentWidget(widget)
        try:
            if target == "map" and item_id:
                self.map_route_tab.select_point_id(item_id)
            elif target == "photo" and item_id:
                self.photo_tab.select_photo_id(item_id)
            elif target == "building" and item_id:
                self.building_tab.select_point_id(item_id)
        except Exception:
            logger.exception("품질검사 대상 행 포커스 실패: %s/%s", target, item_id)

    def save_map_snapshot(self, path):
        """Temporarily expose the route map so Chromium paints a real frame.

        Capturing QWebEngineView from the hidden project tab returns an all-white
        image on some Windows GPU/DPI combinations. The original tab is restored
        immediately after the synchronous snapshot attempt.
        """
        previous = self.tabs.currentWidget()
        switched = previous is not self.map_route_tab
        try:
            if switched:
                self.tabs.setCurrentWidget(self.map_route_tab)
                QApplication.processEvents()
            self.map_route_tab.notify_map_visible()
            return self.map_route_tab.save_snapshot(path)
        finally:
            if switched and previous is not None:
                self.tabs.setCurrentWidget(previous)
                QApplication.processEvents()

    def _has_working_data(self) -> bool:
        # v1.4 프로젝트의 민원목록은 호환 로드만 유지하며 활성 작업으로 취급하지 않는다.
        return any([
            self.shared_state.points,
            self.shared_state.markers,
            self.shared_state.routes,
            self.shared_state.team_summaries,
            self.shared_state.overlays,
            self.shared_state.spatial_results,
            self.shared_state.building_registers,
            self.shared_state.photos,
        ])

    def _running_worker_names(self) -> list[str]:
        running = []
        single_worker = getattr(self.address_tab.single_tab, "worker", None)
        if single_worker is not None and single_worker.isRunning():
            running.append("단건 주소·장소 검색")
        batch_worker = getattr(self.address_tab.batch_tab, "worker", None)
        if batch_worker is not None and batch_worker.isRunning():
            running.append("대량 주소·장소 검색")
        building_worker = getattr(self.building_tab, "building_worker", None)
        if building_worker is not None and building_worker.isRunning():
            running.append("건축HUB 조회")
        spatial_worker = getattr(self.spatial_tab, "worker", None)
        if spatial_worker is not None and spatial_worker.isRunning():
            running.append("VWorld 공간분석")
        route_worker = getattr(self.map_route_tab, "route_worker", None)
        if route_worker is not None and route_worker.isRunning():
            running.append("경로 API 분석")
        api_worker = getattr(self.settings_tab, "api_worker", None)
        if api_worker is not None and api_worker.isRunning():
            running.append("외부 서비스 연결 확인")
        update_worker = getattr(self.settings_tab, "update_worker", None)
        if update_worker is not None and update_worker.isRunning():
            running.append("업데이트·공지 확인")
        # Coordinator also covers newly added/indirect workers without requiring a
        # new closeEvent branch every time.
        if task_coordinator().active() and not running:
            running.append("백그라운드 작업")
        return running


    def _request_running_worker_cancel(self) -> int:
        """Request cooperative cancellation without terminating worker threads abruptly."""
        requested = task_coordinator().cancel_all_active()
        workers = [
            getattr(getattr(self.address_tab, "single_tab", None), "worker", None),
            getattr(getattr(self.address_tab, "batch_tab", None), "worker", None),
            getattr(self.building_tab, "building_worker", None),
            getattr(self.spatial_tab, "worker", None),
            getattr(self.map_route_tab, "route_worker", None),
            getattr(self.settings_tab, "api_worker", None),
            getattr(self.settings_tab, "update_worker", None),
        ]
        seen = set()
        for worker in workers:
            if worker is None or id(worker) in seen:
                continue
            seen.add(id(worker))
            callback = getattr(worker, "request_cancel", None)
            if not callable(callback):
                callback = getattr(worker, "requestInterruption", None)
            if callable(callback):
                try:
                    callback()
                    requested += 1
                except (RuntimeError, AttributeError, TypeError):
                    continue
        return requested

    def _save_window_settings(self) -> None:
        settings = AppSettingsService.load()
        settings.window_maximized = self.isMaximized()
        if not self.isMaximized() and not self.isFullScreen():
            settings.window_width = max(980, self.width())
            settings.window_height = max(650, self.height())
        AppSettingsService.save(settings)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if os.environ.get("SF_UI_TEST_MODE") == "1":
            try:
                self.map_route_tab.shutdown_map()
                self.spatial_tab.shutdown_map()
            except Exception:
                pass
            SessionRecovery.end_clean()
            event.accept()
            return
        running = self._running_worker_names()
        if running:
            reply = QMessageBox.question(
                self,
                "작업 진행 중",
                "다음 작업이 아직 진행 중입니다: " + ", ".join(running)
                + "\n\n안전하게 중지 요청을 보낼까요? 완료된 부분결과는 각 작업의 기존 보존 규칙을 따릅니다.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.Yes:
                requested = self._request_running_worker_cancel()
                self.statusBar().showMessage(f"작업 중지 요청 {requested}건 전달 · 완료 후 다시 종료하세요.")
            event.ignore()
            return
        settings = AppSettingsService.load()
        if settings.confirm_exit and self._has_working_data():
            reply = QMessageBox.question(
                self,
                "Sunrise Finder 종료 확인",
                "현재 조사지점·경로·공간분석·건축HUB 자료·현장사진 중 하나 이상이 있습니다.\n\n"
                "프로젝트 저장 또는 백업을 완료했는지 확인하세요. 그래도 종료하시겠습니까?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
        self._save_window_settings()
        try:
            self.map_route_tab.shutdown_map()
            self.spatial_tab.shutdown_map()
        except Exception:
            logger.exception("지도 엔진 종료 정리 실패")
        SessionRecovery.end_clean()
        event.accept()

    def key_status_text(self) -> str:
        def label(name: str, value: str) -> str:
            return f"{name} {key_status_label(value)}"

        return "  |  ".join([
            label("지도", self.kakao_js_key or self.vworld_key),
            label("주소검색", self.juso_key or self.kakao_rest_key),
            label("건축자료", self.public_data_key),
            label("경로", self.kakao_rest_key or self.tmap_key),
        ])

    def key_status_html(self) -> str:
        """키 내용과 파일 경로를 노출하지 않는 사용자용 연결 상태."""
        self.statusBar().showMessage(self.key_status_text())

        def row(name: str, value: str) -> str:
            status = key_status_label(value)
            tone = "#087A3C" if status == "인식됨" else "#9A5700"
            display = "준비됨" if status == "인식됨" else "등록 필요"
            return f"<tr><td>{name}</td><td style='color:{tone};font-weight:800'>{display}</td></tr>"

        rows = "".join([
            row("지도", self.kakao_js_key or self.vworld_key),
            row("공간분석", self.vworld_key),
            row("주소검색", self.juso_key or self.kakao_rest_key),
            row("건축자료", self.public_data_key),
            row("경로계산", self.kakao_rest_key or self.tmap_key),
        ])
        return (
            "<h3>서비스 연결 상태</h3>"
            "<p>등록 여부만 표시하며 연결정보의 내용은 표시하지 않습니다.</p>"
            "<table cellspacing='0' cellpadding='6' border='1' style='border-collapse:collapse'>"
            "<tr><th>기능</th><th>상태</th></tr>" + rows + "</table>"
        )

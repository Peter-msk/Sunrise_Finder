# -*- coding: utf-8 -*-
"""지도·팀·경로 워크플로와 선택팀 중심의 컴팩트 화면."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QTime, QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QSpinBox,
    QFileDialog, QGridLayout, QGroupBox, QInputDialog,
    QLabel, QMessageBox, QPushButton, QSizePolicy, QSplitter, QTableWidget,
    QTableWidgetItem, QTimeEdit, QVBoxLayout, QWidget,
)

from sunrise_finder.models import FieldSurveyState, OverlayLayer
from sunrise_finder.services.task_coordinator import bind_qthread
from sunrise_finder.services.activity_log import ActivityLog
from sunrise_finder.services.overlay_service import (
    OverlayParseError, dxf_crs_choices, guess_dxf_epsg, load_overlay_features,
    parse_dxf_raw_geometries,
)
from sunrise_finder.services.route_service import ROUTE_OPTIONS, RouteService
from sunrise_finder.services.route_constraint_service import RouteConstraintService
from sunrise_finder.services.route_efficiency import (
    ROUTE_MODE_FAST, ROUTE_MODE_PRECISE, ROUTE_MODE_MANUAL, ROUTE_MODE_LABELS,
)
from sunrise_finder.services.app_settings_service import AppSettingsService
from sunrise_finder.services.team_route_optimizer import TeamRouteOptimizer
from sunrise_finder.ui.styles import map_route_page_stylesheet
from sunrise_finder.ui.layout_utils import style_button
from sunrise_finder.ui.workflow_components import WorkflowPageHeader
from sunrise_finder.utils.paths import app_base_dir, now_file_stamp
from sunrise_finder.workers.route_worker import RouteBuildWorker
from sunrise_finder.ui.workflows.map_route_runtime import MapRuntimeMixin
from sunrise_finder.ui.workflows.map_route_snapshot import MapRouteSnapshotMixin
from sunrise_finder.ui.workflows.map_route_export import MapRouteExportMixin
from sunrise_finder.ui.workflows.map_route_usage import MapRouteUsageMixin
from sunrise_finder.ui.workflows.map_route_tables import (
    POINT_LIST_UI_COLUMNS, ROUTE_PLAN_UI_COLUMNS,
    configure_table, table_item, set_table_item, apply_marker_widths,
    apply_route_widths,
)
from sunrise_finder.ui.workflows.team_comparison_dialog import TeamComparisonDialog
from sunrise_finder.ui.workflows.map_route_controls import build_route_control_box


class MapRouteTab(MapRouteUsageMixin, MapRouteExportMixin, MapRouteSnapshotMixin, MapRuntimeMixin, QWidget):
    """두 번째 탭: 지도, 지점 역할·팀, 다중 공급자 경로 비교."""
    _OVERLAY_COLOR_PALETTE = ["#e11d48", "#2563eb", "#16a34a", "#f59e0b", "#7c3aed", "#0891b2"]
    def __init__(self, shared_state: FieldSurveyState, get_kakao_js_key_callback: Callable[[], str], get_route_keys_callback: Callable[[], dict], activity_log: ActivityLog | None = None, parent=None):
        super().__init__(parent)
        self.setProperty("uiPage", "route")
        self.setStyleSheet(map_route_page_stylesheet())
        self.shared_state = shared_state
        self.get_kakao_js_key_callback = get_kakao_js_key_callback
        self.get_route_keys_callback = get_route_keys_callback
        self.activity_log = activity_log or ActivityLog()
        self.route_api_logs = []
        self._table_updating = False
        self.map_view = None
        self.map_bridge = None
        self.map_server = None
        self.map_ready = False
        self._map_initializing = False
        self._pending_photo_id = ""
        self._map_recovery_attempts = 0
        self.route_worker = None
        self.team_count = 1
        self._route_run_mode = "all"
        self._route_run_teams: list[str] = []
        self._map_payload_hashes: dict[str, str] = {}
        self._pending_map_parts: set[str] = set()
        self._map_push_timer = QTimer(self)
        self._map_push_timer.setSingleShot(True)
        self._map_push_timer.setInterval(90)
        self._map_push_timer.timeout.connect(self._flush_pending_map_push)
        self._thumbnail_inflight: set[str] = set()
        self.team_count_label = QLabel("1개 팀")
        self.team_count_label.setObjectName("teamCountLabel")
        self.team_count_label.setMinimumWidth(58)
        self.route_option_combo = QComboBox()
        self.route_option_combo.addItems(ROUTE_OPTIONS)
        self.route_constraint_check = QCheckBox("제약 사용")
        self.route_constraint_max_points = QSpinBox()
        self.route_constraint_max_points.setRange(0, 99)
        self.route_constraint_max_points.setSpecialValueText("무제한")
        self.route_constraint_max_points.setSuffix("개/팀")
        self.route_constraint_max_points.setMaximumWidth(88)
        self.route_constraint_max_distance = QDoubleSpinBox()
        self.route_constraint_max_distance.setRange(0.0, 999.0)
        self.route_constraint_max_distance.setDecimals(1)
        self.route_constraint_max_distance.setSpecialValueText("무제한")
        self.route_constraint_max_distance.setSuffix("km")
        self.route_constraint_max_distance.setMaximumWidth(92)
        self.route_constraint_max_duration = QSpinBox()
        self.route_constraint_max_duration.setRange(0, 1440)
        self.route_constraint_max_duration.setSpecialValueText("무제한")
        self.route_constraint_max_duration.setSuffix("분")
        self.route_constraint_max_duration.setMaximumWidth(88)
        self.route_constraint_max_duration.setToolTip("경로 공급자가 반환한 이동시간 한도입니다. 현장 조사시간은 별도 모델로 계산합니다.")
        self.route_constraint_survey_minutes_per_point = QSpinBox()
        self.route_constraint_survey_minutes_per_point.setRange(0, 720)
        self.route_constraint_survey_minutes_per_point.setSpecialValueText("미설정")
        self.route_constraint_survey_minutes_per_point.setSuffix("분/지점")
        self.route_constraint_survey_minutes_per_point.setMaximumWidth(112)
        self.route_constraint_survey_minutes_per_point.setToolTip(
            "담당자가 정한 활성 조사 지점당 평균 현장 조사시간입니다. 자동으로 현장 소요를 추정하지 않습니다."
        )
        self.route_constraint_max_total_work_duration = QSpinBox()
        self.route_constraint_max_total_work_duration.setRange(0, 1440)
        self.route_constraint_max_total_work_duration.setSpecialValueText("무제한")
        self.route_constraint_max_total_work_duration.setSuffix("분")
        self.route_constraint_max_total_work_duration.setMaximumWidth(88)
        self.route_constraint_max_total_work_duration.setToolTip(
            "팀 총 작업시간 한도입니다. 계산식: 경로 이동시간 + 활성 조사 지점 수 × 지점당 평균 조사시간."
        )
        self.route_constraint_work_window_check = QCheckBox("작업시간대")
        self.route_constraint_workday_start = QTimeEdit()
        self.route_constraint_workday_start.setDisplayFormat("HH:mm")
        self.route_constraint_workday_start.setTime(QTime(9, 0))
        self.route_constraint_workday_start.setMaximumWidth(78)
        self.route_constraint_workday_start.setToolTip("당일 팀 작업을 시작하는 계획 시각입니다.")
        self.route_constraint_workday_end = QTimeEdit()
        self.route_constraint_workday_end.setDisplayFormat("HH:mm")
        self.route_constraint_workday_end.setTime(QTime(17, 0))
        self.route_constraint_workday_end.setMaximumWidth(78)
        self.route_constraint_workday_end.setToolTip("당일 팀 작업이 끝나야 하는 계획 시각입니다.")
        self.route_constraint_time_formula = QLabel("총시간 = 이동 + 지점수 × 조사분")
        self.route_constraint_time_formula.setProperty("uiRole", "statusBadge")
        self.route_constraint_time_formula.setToolTip(
            "사용자가 입력한 평균값에 기반한 계획 추정치입니다. 현장 대기·휴식·교통 변동은 포함하지 않습니다."
        )
        for widget in (
            self.route_constraint_check, self.route_constraint_max_points,
            self.route_constraint_max_distance, self.route_constraint_max_duration,
            self.route_constraint_survey_minutes_per_point, self.route_constraint_max_total_work_duration,
            self.route_constraint_work_window_check, self.route_constraint_workday_start,
            self.route_constraint_workday_end,
        ):
            if isinstance(widget, QCheckBox):
                widget.stateChanged.connect(self._route_constraints_changed)
            elif isinstance(widget, QTimeEdit):
                widget.timeChanged.connect(self._route_constraints_changed)
            else:
                widget.valueChanged.connect(self._route_constraints_changed)
        self.route_analysis_mode_combo = QComboBox()
        self.route_analysis_mode_combo.addItem("빠른 분석", ROUTE_MODE_FAST)
        self.route_analysis_mode_combo.addItem("정밀 비교", ROUTE_MODE_PRECISE)
        self.route_analysis_mode_combo.addItem("사용자 지정 순서", ROUTE_MODE_MANUAL)
        saved_mode = AppSettingsService.load().route_analysis_mode
        saved_index = self.route_analysis_mode_combo.findData(saved_mode)
        self.route_analysis_mode_combo.setCurrentIndex(max(0, saved_index))
        self.route_analysis_mode_combo.setMinimumWidth(150)
        self.route_analysis_mode_combo.setToolTip(
            "빠른 분석: 로컬 순서 계산 후 팀당 최종 API 1회\n"
            "정밀 비교: 로컬 상위 후보 최대 2개 API 비교\n"
            "사용자 지정 순서: 마커에서 정한 순서를 그대로 팀당 1회 요청"
        )
        # 구 회귀검사와 플러그인 호환용 비표시 별칭. 실제 UI·정책은 분석모드 콤보가 담당한다.
        self.optimize_order_check = QCheckBox()
        self.optimize_order_check.setVisible(False)
        self.expected_calls_label = QLabel("예상 0건 · 5분 캐시 적중 시 0건")
        self.expected_calls_label.setProperty("uiRole", "statusBadge")
        self.expected_calls_label.setWordWrap(True)
        self.expected_calls_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.expected_calls_label.setToolTip("5분 이내 동일 경로 캐시가 있으면 실제 호출은 0건까지 줄어듭니다.")
        self.route_analysis_mode_combo.currentIndexChanged.connect(self._on_route_analysis_mode_changed)
        self.route_team_combo = QComboBox()
        self.route_team_combo.setMinimumWidth(76)
        self.route_team_combo.setMaximumWidth(100)
        self.route_team_combo.addItem("01팀", "1팀")
        self.provider_chain_label = QLabel("자동: 카카오모빌리티 → 네이버(준비) → TMAP")
        self.provider_chain_label.setProperty("uiRole", "statusBadge")
        self.provider_chain_label.setToolTip("네이버 Directions는 코드만 준비되어 있고 기본 비활성입니다.")
        self.marker_table = QTableWidget()
        self.marker_table.setColumnCount(len(POINT_LIST_UI_COLUMNS))
        self.marker_table.setHorizontalHeaderLabels(POINT_LIST_UI_COLUMNS)
        self.route_table = QTableWidget()
        self.route_table.setColumnCount(len(ROUTE_PLAN_UI_COLUMNS))
        self.route_table.setHorizontalHeaderLabels(ROUTE_PLAN_UI_COLUMNS)
        for table in (self.marker_table, self.route_table):
            self._configure_table(table)
        self.marker_table.itemChanged.connect(self.on_marker_table_changed)
        self.marker_table.cellClicked.connect(self.focus_marker_from_table)
        self.route_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.route_table.cellClicked.connect(self.focus_route_from_table)

        btn_assign = QPushButton("경로 배정")
        self.btn_plan = QPushButton("경로 분석")
        self.btn_plan_selected = QPushButton("선택팀 재분석")
        self.btn_compare = QPushButton("팀별 비교")
        self.btn_route_focus_clear = QPushButton("전체 경로")
        self.btn_route_cancel = QPushButton("분석 중지")
        self.btn_route_cancel.setEnabled(False)
        btn_export_csv = QPushButton("CSV 내보내기")
        self.btn_route_reset = QPushButton("초기화")
        for button, role, width in (
            (btn_assign, "route", 92), (self.btn_plan, "primary", 104),
            (self.btn_plan_selected, "primary", 132), (self.btn_compare, "route", 94),
            (self.btn_route_cancel, "danger", 90), (self.btn_route_focus_clear, "neutral", 90),
            (btn_export_csv, "export", 110), (self.btn_route_reset, "neutral", 82),
        ):
            style_button(button, role=role, width=width, expanding=True)
        btn_assign.clicked.connect(self.assign_teams)
        self.btn_plan.clicked.connect(self.build_routes)
        self.btn_plan_selected.clicked.connect(self.build_selected_team_route)
        self.btn_compare.clicked.connect(self.show_team_comparison)
        self.btn_route_focus_clear.clicked.connect(self.clear_route_focus)
        self.btn_route_cancel.clicked.connect(self.cancel_route_analysis)
        btn_export_csv.clicked.connect(self.export_selected_csv)
        self.btn_route_reset.clicked.connect(self.reset_team_routes)
        self.route_team_combo.currentIndexChanged.connect(self.on_team_filter_changed)

        self.route_overlay_combo = QComboBox()
        self.route_overlay_combo.setMinimumWidth(190)
        self.route_overlay_visible = QCheckBox("지도 표시")
        self.route_overlay_visible.setChecked(True)
        self.btn_route_overlay_add = QPushButton("사업구간 추가")
        self.btn_route_overlay_remove = QPushButton("선택 레이어 제거")
        style_button(self.btn_route_overlay_add, role="project", width=112)
        style_button(self.btn_route_overlay_remove, role="neutral", width=126)
        self.btn_route_overlay_add.clicked.connect(self.add_route_overlay_file)
        self.btn_route_overlay_remove.clicked.connect(self.remove_selected_route_overlay)
        self.route_overlay_combo.currentIndexChanged.connect(self._sync_route_overlay_controls)
        self.route_overlay_visible.stateChanged.connect(self._toggle_selected_route_overlay)

        self.map_widget = QWidget()
        self.map_widget.setObjectName("mapHost")
        self.map_widget.setMinimumWidth(360)
        self.map_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.map_host_layout = QVBoxLayout(self.map_widget)
        self.map_host_layout.setContentsMargins(0, 0, 0, 0)
        self.map_placeholder = QLabel(
            "지도 탭을 처음 열 때 지도 엔진을 불러옵니다.\n"
            "초기화 중에는 잠시 기다려 주세요."
        )
        self.map_placeholder.setAlignment(Qt.AlignCenter)
        self.map_placeholder.setProperty("uiRole", "emptyHint")
        self.map_host_layout.addWidget(self.map_placeholder, 1)

        left_panel = QGroupBox("지도")
        left_panel.setObjectName("panelBox")
        left_panel.setProperty("uiCard", "mapCanvas")
        left_panel.setMinimumWidth(420)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(4, 6, 4, 4)
        left_layout.setSpacing(3)
        left_layout.addWidget(self.map_widget, 1)

        control_box = build_route_control_box(self, btn_assign, btn_export_csv)

        overlay_box = QGroupBox("사업구간 · 참고 레이어")
        overlay_box.setObjectName("panelBox")
        overlay_box.setProperty("uiCard", "referenceOverlay")
        overlay_grid = QGridLayout(overlay_box)
        overlay_grid.setContentsMargins(5, 5, 5, 5)
        overlay_grid.setHorizontalSpacing(5)
        overlay_grid.setVerticalSpacing(3)
        overlay_grid.addWidget(QLabel("레이어"), 0, 0)
        overlay_grid.addWidget(self.route_overlay_combo, 0, 1, 1, 3)
        overlay_grid.addWidget(self.route_overlay_visible, 0, 4)
        overlay_grid.addWidget(self.btn_route_overlay_add, 0, 5)
        overlay_grid.addWidget(self.btn_route_overlay_remove, 0, 6)
        overlay_grid.setColumnStretch(3, 1)

        marker_box = QGroupBox("지점 목록")
        marker_box.setObjectName("panelBox")
        marker_box.setProperty("uiCard", "markerList")
        marker_layout = QVBoxLayout(marker_box)
        marker_layout.setContentsMargins(4, 6, 4, 4)
        marker_layout.addWidget(self.marker_table)

        route_box = QGroupBox("경로 목록")
        route_box.setObjectName("panelBox")
        route_box.setProperty("uiCard", "routeList")
        route_layout = QVBoxLayout(route_box)
        route_layout.setContentsMargins(4, 6, 4, 4)
        route_layout.addWidget(self.route_table)

        self.right_body = QSplitter(Qt.Vertical)
        self.right_body.addWidget(marker_box)
        self.right_body.addWidget(route_box)
        self.right_body.setSizes([330, 270])
        self.right_body.setStretchFactor(0, 1)
        self.right_body.setStretchFactor(1, 1)
        self.right_body.setChildrenCollapsible(False)

        right_panel = QWidget()
        right_panel.setMinimumWidth(420)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(4, 0, 0, 0)
        right_layout.setSpacing(4)
        right_layout.addWidget(control_box, 0)
        right_layout.addWidget(overlay_box, 0)
        right_layout.addWidget(self.right_body, 1)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([640, 640])
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.page_header = WorkflowPageHeader(
            "02", "지도·팀 경로", "조사 지점을 팀별로 배정하고 카카오모빌리티 우선 실제 도로 경로를 분석합니다.", "경로 준비"
        )
        layout.addWidget(self.page_header)
        layout.addWidget(splitter, 1)
        self.refresh(push_map=False)

    def _configure_table(self, table: QTableWidget) -> None:
        configure_table(table)

    def _table_item(self, value, editable: bool = False, center: bool = False) -> QTableWidgetItem:
        return table_item(value, editable=editable, center=center)

    def _set_table_item(self, table: QTableWidget, row: int, col: int, value, editable: bool = False, center: bool = False) -> None:
        set_table_item(table, row, col, value, editable=editable, center=center)

    def _apply_marker_table_widths(self) -> None:
        apply_marker_widths(self.marker_table)

    def _apply_route_table_widths(self) -> None:
        apply_route_widths(self.route_table)

    def _overlay_payloads(self) -> list[dict]:
        """경로 지도에는 사업구간·참고 레이어만 표시한다."""
        return [
            layer.to_map_payload() for layer in self.shared_state.overlays
            if layer.analysis_role in {"project_boundary", "reference"}
        ]

    def _vworld_layer_payloads(self) -> list[dict]:
        return []

    def _route_overlay_layers(self) -> list[OverlayLayer]:
        return [
            layer for layer in self.shared_state.overlays
            if layer.analysis_role in {"project_boundary", "reference"}
        ]

    def _refresh_route_overlay_combo(self) -> None:
        current = str(self.route_overlay_combo.currentData() or "")
        self.route_overlay_combo.blockSignals(True)
        self.route_overlay_combo.clear()
        layers = self._route_overlay_layers()
        if not layers:
            self.route_overlay_combo.addItem("등록된 사업구간 없음", "")
        else:
            for layer in layers:
                role = "사업구간" if layer.analysis_role == "project_boundary" else "참고"
                self.route_overlay_combo.addItem(f"{role} · {layer.name}", layer.layer_id)
        idx = self.route_overlay_combo.findData(current)
        self.route_overlay_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.route_overlay_combo.blockSignals(False)
        self._sync_route_overlay_controls()

    def _selected_route_overlay(self) -> OverlayLayer | None:
        layer_id = str(self.route_overlay_combo.currentData() or "")
        return next((layer for layer in self._route_overlay_layers() if layer.layer_id == layer_id), None)

    def _sync_route_overlay_controls(self, *_args) -> None:
        layer = self._selected_route_overlay()
        enabled = layer is not None
        self.route_overlay_visible.blockSignals(True)
        self.route_overlay_visible.setEnabled(enabled)
        self.route_overlay_visible.setChecked(bool(layer.visible) if layer else False)
        self.route_overlay_visible.blockSignals(False)
        self.btn_route_overlay_remove.setEnabled(enabled)

    def _toggle_selected_route_overlay(self, state: int) -> None:
        layer = self._selected_route_overlay()
        if layer is None:
            return
        layer.visible = bool(state)
        self._schedule_map_push("overlays")

    def add_route_overlay_file(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "사업구간 파일 선택", str(app_base_dir()),
            "Spatial Files (*.dxf *.kml *.kmz *.geojson *.json *.shp *.gpkg)",
        )
        if not path_str:
            return
        path = Path(path_str)
        dxf_epsg = None
        if path.suffix.lower() == ".dxf":
            try:
                raw_entities = parse_dxf_raw_geometries(path)
            except OverlayParseError as exc:
                QMessageBox.critical(self, "DXF 읽기 오류", str(exc))
                return
            guessed = guess_dxf_epsg(raw_entities)
            choices = dxf_crs_choices()
            labels = [item[0] for item in choices]
            default_idx = next((idx for idx, (_label, code) in enumerate(choices) if code == guessed), 0)
            picked_label, ok = QInputDialog.getItem(
                self, "DXF 좌표계 선택",
                f"DXF 파일은 좌표계 정보가 없습니다.\n자동추정: {guessed or '판별 실패'}\n실제 CAD 좌표계를 선택하세요.",
                labels, default_idx, False,
            )
            if not ok:
                return
            dxf_epsg = dict(choices)[picked_label]
        try:
            features, source_format, crs_used = load_overlay_features(path, dxf_epsg=dxf_epsg)
        except OverlayParseError as exc:
            QMessageBox.critical(self, "사업구간 불러오기 오류", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "사업구간 불러오기 오류", f"예상치 못한 오류: {exc}")
            return
        if not features:
            QMessageBox.warning(self, "형상 없음", "파일에서 표시할 형상을 찾지 못했습니다.")
            return
        layer_index = len(self.shared_state.overlays)
        vertex_count = sum(len(feature.get("coordinates", []) or []) for feature in features)
        layer = OverlayLayer(
            layer_id=f"OV{layer_index + 1}_{now_file_stamp()}", name=path.stem,
            source_format=source_format, source_path=str(path),
            color=self._OVERLAY_COLOR_PALETTE[layer_index % len(self._OVERLAY_COLOR_PALETTE)],
            coordinate_system_used=crs_used,
            analysis_role=("project_boundary" if not any(
                item.analysis_role == "project_boundary" for item in self.shared_state.overlays
            ) else "reference"),
            feature_count=len(features), vertex_count=vertex_count, features=features,
        )
        self.shared_state.overlays.append(layer)
        self.activity_log.add("경로지도 사업구간 추가", f"'{layer.name}' 형상 {len(features)}건")
        self._refresh_route_overlay_combo()
        idx = self.route_overlay_combo.findData(layer.layer_id)
        if idx >= 0:
            self.route_overlay_combo.setCurrentIndex(idx)
        self._schedule_map_push("overlays")
        self._run_map_js(
            "window.SunriseFinderMap && window.SunriseFinderMap.focusOverlay(%s);"
            % json.dumps(layer.layer_id)
        )

    def remove_selected_route_overlay(self) -> None:
        layer = self._selected_route_overlay()
        if layer is None:
            return
        answer = QMessageBox.question(
            self, "레이어 제거", f"'{layer.name}' 레이어를 제거하시겠습니까?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.shared_state.overlays = [item for item in self.shared_state.overlays if item.layer_id != layer.layer_id]
        self.activity_log.add("경로지도 레이어 제거", layer.name)
        self._refresh_route_overlay_combo()
        self._schedule_map_push("overlays")

    def reload_map(self) -> None:
        self.reload_map_page()

    @staticmethod
    def _compact_route_status(status: str) -> str:
        value = str(status or "")
        if value == "경로조회성공":
            return "성공"
        if value == "경로요약성공":
            return "요약성공"
        if value == "부분성공":
            return "부분성공"
        if value in {"TMAP키없음", "경로API키없음"}:
            return "키 없음"
        if value == "시점/종점필요":
            return "시·종점 필요"
        if value == "좌표오류":
            return "좌표 오류"
        if value == "경로요청실패":
            return "실패"
        return value or "대기"

    @staticmethod
    def _team_display_name(team: str) -> str:
        digits = "".join(ch for ch in str(team or "") if ch.isdigit())
        return f"{int(digits or 0):02d}팀" if digits else (str(team or "-") or "-")

    def _selected_team(self) -> str:
        data = self.route_team_combo.currentData()
        return str(data or self.route_team_combo.currentText() or "1팀")

    @staticmethod
    def _distance_km_number(value) -> str:
        try:
            return f"{float(value or 0) / 1000.0:.1f}"
        except Exception:
            return "0.0"

    @staticmethod
    def _duration_minutes_number(value) -> str:
        try:
            seconds = float(value or 0)
            return str(max(0, int(round(seconds / 60.0))))
        except Exception:
            return "0"

    @staticmethod
    def _money_number(value) -> str:
        try:
            return f"{int(round(float(value or 0))):,}"
        except Exception:
            return "0"

    def _route_ui_row(self, route) -> list[str]:
        waypoint_text = ", ".join(str(value) for value in (route.waypoints or []) if str(value).strip()) or "-"
        path_text = f"시점: {route.start or '-'} | 경유: {waypoint_text} | 종점: {route.end or '-'}"
        return [
            self._team_display_name(route.team),
            path_text,
            self._distance_km_number(route.total_distance_m),
            self._duration_minutes_number(route.total_duration_sec),
            self._money_number(route.toll_cost),
        ]

    def _refresh_route_tables(self) -> None:
        selected_team = self._selected_team()
        self._table_updating = True
        try:
            self.route_table.setRowCount(0)
            for route in self.shared_state.routes:
                if str(route.team) != selected_team:
                    continue
                row = self.route_table.rowCount()
                self.route_table.insertRow(row)
                values = self._route_ui_row(route)
                for col, value in enumerate(values):
                    self._set_table_item(self.route_table, row, col, value, editable=False, center=col != 1)
                first = self.route_table.item(row, 0)
                if first is not None:
                    first.setData(Qt.UserRole, route.route_id)
                    first.setToolTip(
                        f"{self._team_display_name(route.team)} 경로를 지도에서 강조합니다.\n"
                        f"공급자: {route.provider or '-'}\n상태: {self._compact_route_status(route.status)}\n"
                        f"최적화: {route.optimization_method or '-'}"
                    )
                path_item = self.route_table.item(row, 1)
                if path_item is not None:
                    path_item.setToolTip(values[1])
        finally:
            self._table_updating = False
        self._apply_route_table_widths()

    def refresh(self, push_map: bool = True) -> None:
        self._sync_route_constraint_controls()
        self._refresh_team_combo()
        self._refresh_route_overlay_combo()
        selected_team = self._selected_team()
        self._table_updating = True
        try:
            self.marker_table.setRowCount(0)
            for marker in self.shared_state.markers:
                if str(marker.team) != selected_team:
                    continue
                row = self.marker_table.rowCount()
                self.marker_table.insertRow(row)
                values = [self._team_display_name(marker.team), marker.name, marker.address, marker.memo]
                for col, value in enumerate(values):
                    name = POINT_LIST_UI_COLUMNS[col]
                    editable = name in {"지점명", "메모"}
                    self._set_table_item(self.marker_table, row, col, value, editable=editable, center=col == 0)
                first = self.marker_table.item(row, 0)
                if first is not None:
                    first.setData(Qt.UserRole, str(marker.point_id))
                    first.setToolTip(
                        f"{self._team_display_name(marker.team)} · {(f'경유{int(getattr(marker, 'waypoint_order', 0) or 0)}' if marker.role == '경유지' else marker.role) or '미지정'} · "
                        f"{'우선 조사' if getattr(marker, 'route_priority', False) else '일반'} · "
                        f"{'표시' if marker.visible else '숨김'}"
                    )
        finally:
            self._table_updating = False
        self._apply_marker_table_widths()
        self._refresh_route_tables()
        if push_map and self.map_ready:
            self._schedule_map_push("markers", "routes", "overlays", "photos")
        marker_count = len([m for m in self.shared_state.markers if str(m.team) == selected_team])
        route_count = len([r for r in self.shared_state.routes if str(r.team) == selected_team])
        tone = "success" if route_count else ("warning" if marker_count else "neutral")
        self.page_header.set_status(
            f"{self._team_display_name(selected_team)} · 지점 {marker_count} · 경로 {route_count}", tone
        )
        self._update_expected_calls_label()

    def on_marker_table_changed(self, item: QTableWidgetItem) -> None:
        if self._table_updating or item is None:
            return
        row = item.row()
        col = item.column()
        first = self.marker_table.item(row, 0)
        point_id = first.data(Qt.UserRole) if first is not None else None
        marker = next((m for m in self.shared_state.markers if str(m.point_id) == str(point_id)), None)
        if marker is None:
            return
        column_name = POINT_LIST_UI_COLUMNS[col] if col < len(POINT_LIST_UI_COLUMNS) else ""
        if column_name == "지점명":
            marker.name = item.text().strip() or marker.name
            for point in self.shared_state.points:
                if str(point.point_id) == str(marker.point_id):
                    point.name = marker.name
                    break
        elif column_name == "메모":
            marker.memo = item.text().strip()
        else:
            return
        self._schedule_map_push("markers")

    def _route_analysis_mode(self) -> str:
        return str(self.route_analysis_mode_combo.currentData() or ROUTE_MODE_FAST)

    def _current_expected_calls(self, teams: list[str] | None = None) -> int:
        target_teams = list(teams or self._configured_active_teams())
        return RouteService.estimate_api_calls(
            self.shared_state.markers, target_teams, self._route_analysis_mode(),
            self.get_route_keys_callback() or {},
        )

    def _update_expected_calls_label(self) -> None:
        calls = self._current_expected_calls()
        self.expected_calls_label.setText(f"예상 {calls}건 · 5분 캐시 0건 가능")

    def _on_route_analysis_mode_changed(self, _index: int = 0) -> None:
        mode = self._route_analysis_mode()
        self.optimize_order_check.setChecked(mode != ROUTE_MODE_MANUAL)
        settings = AppSettingsService.load()
        settings.route_analysis_mode = mode
        AppSettingsService.save(settings)
        self._update_expected_calls_label()

    def set_manual_route_mode(self) -> None:
        index = self.route_analysis_mode_combo.findData(ROUTE_MODE_MANUAL)
        if index >= 0 and self.route_analysis_mode_combo.currentIndex() != index:
            self.route_analysis_mode_combo.setCurrentIndex(index)
        self.page_header.set_status("사용자 지정 순서 · 변경팀 재분석 필요", "warning")

    def assign_teams(self) -> None:
        if not self.shared_state.markers:
            QMessageBox.warning(self, "팀 배정", "먼저 주소·좌표 변환 결과를 통합 지점으로 반영하세요.")
            return
        active_count = len([m for m in self.shared_state.markers if m.visible and m.role != "제외"]) or len(self.shared_state.markers)
        max_team_count = max(1, min(active_count, TeamRouteOptimizer.MAX_TEAM_COUNT))
        team_count, ok = QInputDialog.getInt(
            self,
            "팀 배정",
            "팀 몇 개로 편성할까요?\n예: 1개 팀, 2개 팀, 5개 팀 등 필요한 팀 수를 숫자로 입력하세요.",
            max(1, min(int(getattr(self, "team_count", 1) or 1), max_team_count)),
            1,
            max_team_count,
            1,
        )
        if not ok:
            return
        conflicts = TeamRouteOptimizer.fixed_assignment_conflicts(self.shared_state.markers, int(team_count))
        endpoint_conflicts = TeamRouteOptimizer.fixed_endpoint_conflicts(self.shared_state.markers)
        if conflicts or endpoint_conflicts:
            conflict_markers = list({str(m.point_id): m for m in conflicts + endpoint_conflicts}.values())
            locked = ", ".join(f"{m.name or m.point_id} ({m.team}/{m.role})" for m in conflict_markers[:5])
            more = f" 외 {len(conflict_markers) - 5}개" if len(conflict_markers) > 5 else ""
            reasons = []
            if conflicts:
                reasons.append(f"고정 지점 팀이 {team_count}개 팀 범위 밖에 있음")
            if endpoint_conflicts:
                reasons.append("출발·복귀 고정 역할이 유효하지 않거나 한 팀에 중복됨")
            QMessageBox.warning(
                self,
                "경로 배정 제약 충돌",
                f"{'; '.join(reasons)}.\n{locked}{more}\n\n"
                "팀 수를 늘리거나 지도 팝업에서 해당 고정을 해제·정리한 뒤 다시 배정하세요.",
            )
            return
        self.team_count = int(team_count)
        self.team_count_label.setText(f"{self.team_count}개 팀")
        self.shared_state.markers = TeamRouteOptimizer.assign_balanced_route_roles(self.shared_state.markers, self.team_count)
        fast_index = self.route_analysis_mode_combo.findData(ROUTE_MODE_FAST)
        if fast_index >= 0:
            self.route_analysis_mode_combo.setCurrentIndex(fast_index)
        # 재편성 후 과거 경로가 남아 있으면 새 팀 배정과 혼동되므로 경로 결과만 즉시 비운다.
        self.shared_state.routes = []
        self.shared_state.team_summaries = []
        self.shared_state.route_constraint_findings = []
        self.route_api_logs = []
        self.activity_log.add("팀 배정", f"{self.team_count}개 팀 예비 편성 및 시점·경유지·종점 자동 지정")
        self.refresh()
        QMessageBox.information(
            self,
            "팀 배정 완료",
            f"{self.team_count}개 팀으로 편성했습니다.\n"
            "각 팀의 시점·경유지·종점은 좌표와 균등분배 기준으로 자동 지정했습니다.\n\n"
            "이후 [경로 분석]을 누르면 편성된 모든 팀 경로를 순서대로 분석합니다.",
        )

    def reset_team_routes(self) -> None:
        if getattr(self, "route_worker", None) is not None and self.route_worker.isRunning():
            QMessageBox.warning(self, "초기화 불가", "경로 API 분석이 진행 중입니다. 분석이 끝난 뒤 초기화하세요.")
            return
        reply = QMessageBox.question(
            self,
            "팀·경로 초기화",
            "지점 데이터는 유지하고, 팀 배정·시점/경유지/종점 역할·경로 분석 결과만 초기화합니다.\n\n계속하시겠습니까?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        for marker in self.shared_state.markers:
            marker.team = "1팀"
            marker.role = "미지정"
            marker.waypoint_order = 0
        self.team_count = 1
        self.team_count_label.setText("1개 팀")
        self.shared_state.routes = []
        self.shared_state.team_summaries = []
        self.shared_state.route_constraint_findings = []
        self.route_api_logs = []
        self.activity_log.add("팀·경로 초기화", "지점 유지, 팀/역할/경로 결과 초기화")
        self.refresh()

    def _configured_active_teams(self) -> list[str]:
        seen: list[str] = []
        for marker in self.shared_state.markers:
            if not marker.visible or marker.role == "제외" or not marker.team:
                continue
            if marker.team not in seen:
                seen.append(marker.team)

        def key(team: str):
            digits = "".join(ch for ch in team if ch.isdigit())
            return int(digits or 9999), team

        return sorted(seen, key=key)

    def _refresh_team_combo(self) -> None:
        teams = self._configured_active_teams() or ["1팀"]
        current = self._selected_team() if self.route_team_combo.count() else teams[0]
        self.route_team_combo.blockSignals(True)
        self.route_team_combo.clear()
        for team in teams:
            self.route_team_combo.addItem(self._team_display_name(team), team)
        idx = next((i for i in range(self.route_team_combo.count()) if str(self.route_team_combo.itemData(i)) == current), -1)
        self.route_team_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.route_team_combo.blockSignals(False)

    def on_team_filter_changed(self, _index: int = -1) -> None:
        if self._table_updating:
            return
        self.refresh(push_map=False)
        team = self._selected_team()
        route = next((r for r in self.shared_state.routes if str(r.team) == team), None)
        if route is not None and self.map_ready:
            self._run_map_js(
                "window.SunriseFinderMap && window.SunriseFinderMap.focusRoute(%s);"
                % json.dumps(str(route.route_id))
            )

    def _sync_route_constraint_controls(self) -> None:
        profile = self.shared_state.route_constraints
        controls = (
            self.route_constraint_check, self.route_constraint_max_points,
            self.route_constraint_max_distance, self.route_constraint_max_duration,
            self.route_constraint_survey_minutes_per_point, self.route_constraint_max_total_work_duration,
            self.route_constraint_work_window_check, self.route_constraint_workday_start,
            self.route_constraint_workday_end,
        )
        for widget in controls:
            widget.blockSignals(True)
        try:
            self.route_constraint_check.setChecked(bool(profile.enabled))
            self.route_constraint_max_points.setValue(max(0, int(profile.max_points_per_team or 0)))
            self.route_constraint_max_distance.setValue(max(0.0, float(profile.max_distance_km or 0.0)))
            self.route_constraint_max_duration.setValue(max(0, int(profile.max_duration_minutes or 0)))
            self.route_constraint_survey_minutes_per_point.setValue(max(0, int(profile.survey_minutes_per_point or 0)))
            self.route_constraint_max_total_work_duration.setValue(max(0, int(profile.max_total_work_minutes or 0)))
            has_work_window = bool(str(profile.workday_start or "").strip() or str(profile.workday_end or "").strip())
            self.route_constraint_work_window_check.setChecked(has_work_window)
            start_time = QTime.fromString(str(profile.workday_start or ""), "HH:mm")
            end_time = QTime.fromString(str(profile.workday_end or ""), "HH:mm")
            self.route_constraint_workday_start.setTime(start_time if start_time.isValid() else QTime(9, 0))
            self.route_constraint_workday_end.setTime(end_time if end_time.isValid() else QTime(17, 0))
            for widget in (
                self.route_constraint_max_points, self.route_constraint_max_distance,
                self.route_constraint_max_duration, self.route_constraint_survey_minutes_per_point,
                self.route_constraint_max_total_work_duration,
            ):
                widget.setEnabled(bool(profile.enabled))
            self.route_constraint_work_window_check.setEnabled(bool(profile.enabled))
            self.route_constraint_workday_start.setEnabled(bool(profile.enabled and has_work_window))
            self.route_constraint_workday_end.setEnabled(bool(profile.enabled and has_work_window))
        finally:
            for widget in controls:
                widget.blockSignals(False)

    def _route_constraints_changed(self, *_args) -> None:
        profile = self.shared_state.route_constraints
        profile.enabled = self.route_constraint_check.isChecked()
        profile.max_points_per_team = int(self.route_constraint_max_points.value())
        profile.max_distance_km = float(self.route_constraint_max_distance.value())
        profile.max_duration_minutes = int(self.route_constraint_max_duration.value())
        profile.survey_minutes_per_point = int(self.route_constraint_survey_minutes_per_point.value())
        profile.max_total_work_minutes = int(self.route_constraint_max_total_work_duration.value())
        if self.route_constraint_work_window_check.isChecked():
            profile.workday_start = self.route_constraint_workday_start.time().toString("HH:mm")
            profile.workday_end = self.route_constraint_workday_end.time().toString("HH:mm")
        else:
            profile.workday_start = ""
            profile.workday_end = ""
        for widget in (
            self.route_constraint_max_points, self.route_constraint_max_distance,
            self.route_constraint_max_duration, self.route_constraint_survey_minutes_per_point,
            self.route_constraint_max_total_work_duration,
        ):
            widget.setEnabled(profile.enabled)
        self.route_constraint_work_window_check.setEnabled(profile.enabled)
        self.route_constraint_workday_start.setEnabled(bool(profile.enabled and self.route_constraint_work_window_check.isChecked()))
        self.route_constraint_workday_end.setEnabled(bool(profile.enabled and self.route_constraint_work_window_check.isChecked()))

    def _validate_route_teams(self, teams: list[str]) -> bool:
        if not teams:
            QMessageBox.warning(self, "경로 분석", "분석할 팀이 없습니다. 먼저 [경로 배정]을 실행하세요.")
            return False
        missing = []
        for team in teams:
            members = [m for m in self.shared_state.markers if m.visible and m.role != "제외" and m.team == team]
            if not any(m.role == "시점" for m in members) or not any(m.role == "종점" for m in members):
                missing.append(team)
        if missing:
            QMessageBox.warning(
                self,
                "시점·종점 확인",
                "다음 팀은 시점 또는 종점이 없어 경로를 분석할 수 없습니다: " + ", ".join(missing)
                + "\n\n[경로 배정]을 다시 실행하거나 지점 역할을 수정하세요.",
            )
            return False
        return True

    def _set_route_controls_running(self, running: bool) -> None:
        self.btn_plan.setEnabled(not running)
        self.btn_plan_selected.setEnabled(not running)
        self.route_team_combo.setEnabled(not running)
        self.btn_route_cancel.setEnabled(running)
        self.btn_route_reset.setEnabled(not running)

    def _start_route_worker(self, teams: list[str], mode: str) -> None:
        if getattr(self, "route_worker", None) is not None and self.route_worker.isRunning():
            return
        if not self._validate_route_teams(teams):
            return
        violations = RouteConstraintService.precheck(self.shared_state.route_constraints, self.shared_state.markers, teams)
        if violations:
            assessed_teams = {item.team for item in violations}
            new_findings = [item.to_finding() for item in violations]
            self.shared_state.route_constraint_findings = RouteConstraintService.replace_findings_for_teams(
                self.shared_state.route_constraint_findings, assessed_teams, new_findings
            )
            QMessageBox.warning(
                self, "경로 제약조건 확인",
                "설정한 팀별 지점수 제한을 초과했습니다.\n" + "\n".join(item.message() for item in violations[:8]),
            )
            return
        self.team_count = len(self._configured_active_teams())
        self.team_count_label.setText(f"{self.team_count}개 팀")
        self._route_run_mode = mode
        self._route_run_teams = list(teams)
        self._set_route_controls_running(True)
        if mode == "selected":
            self.btn_plan_selected.setText(f"{teams[0]} 분석 준비...")
        else:
            self.btn_plan.setText(f"전체 {len(teams)}개 팀 분석 준비...")
        expected_calls = self._current_expected_calls(teams)
        self.expected_calls_label.setText(f"이번 분석 {expected_calls}건 예상")
        self.route_worker = RouteBuildWorker(
            self.shared_state.markers,
            self.route_option_combo.currentText(),
            self.team_count,
            self.get_route_keys_callback() or {},
            self._route_analysis_mode() != ROUTE_MODE_MANUAL,
            selected_teams=teams if mode == "selected" else None,
            optimize_assignment_via_api=False,
            analysis_mode=self._route_analysis_mode(),
        )
        self.route_worker.progress.connect(self._on_route_progress)
        self.route_worker.finished_ok.connect(self._on_routes_built)
        self.route_worker.cancelled.connect(self._on_routes_cancelled)
        self.route_worker.error.connect(self._on_routes_error)
        bind_qthread(self.route_worker, "route_analysis", total=len(teams))
        self.route_worker.start()

    def build_routes(self) -> None:
        self._start_route_worker(self._configured_active_teams(), "all")

    def build_selected_team_route(self) -> None:
        team = self._selected_team().strip()
        if not team:
            QMessageBox.warning(self, "선택팀 경로 분석", "분석할 팀을 선택하세요.")
            return
        self._start_route_worker([team], "selected")

    def cancel_route_analysis(self) -> None:
        worker = getattr(self, "route_worker", None)
        if worker is None or not worker.isRunning():
            return
        self.btn_route_cancel.setEnabled(False)
        if self._route_run_mode == "selected":
            self.btn_plan_selected.setText("현재 요청 완료 후 중지 중...")
        else:
            self.btn_plan.setText("현재 팀 완료 후 중지 중...")
        worker.request_cancel()

    def _on_route_progress(self, current: int, total: int, team: str, status: str) -> None:
        target = self.btn_plan_selected if self._route_run_mode == "selected" else self.btn_plan
        if status == "분석 시작":
            target.setText(f"{current}/{total} {team} 경로 분석 중...")
        elif team == "팀편성":
            target.setText(f"경로 API {status}")
        else:
            target.setText(f"{current}/{total} {team} {self._compact_route_status(status)}")

    def _apply_optimized_markers(self, optimized_markers) -> None:
        by_id = {str(m.point_id): m for m in list(optimized_markers or [])}
        for marker in self.shared_state.markers:
            optimized = by_id.get(str(marker.point_id))
            if optimized is not None:
                marker.team = optimized.team
                marker.role = optimized.role

    def _merge_by_team(existing, incoming):
        incoming_teams = {item.team for item in incoming}
        merged = [item for item in existing if item.team not in incoming_teams]
        merged.extend(incoming)
        def key(item):
            digits = "".join(ch for ch in str(item.team) if ch.isdigit())
            return int(digits or 9999), str(item.team)
        return sorted(merged, key=key)

    def _finish_route_controls(self) -> None:
        self._set_route_controls_running(False)
        self.btn_plan.setText("경로 분석")
        self.btn_plan_selected.setText("선택팀 재분석")
        self._refresh_team_combo()

    def _on_routes_built(self, routes, logs, summaries, optimized_markers) -> None:
        self._apply_optimized_markers(optimized_markers)
        if self._route_run_mode == "selected":
            self.shared_state.routes = self._merge_by_team(self.shared_state.routes, list(routes or []))
            self.shared_state.team_summaries = self._merge_by_team(self.shared_state.team_summaries, list(summaries or []))
            self.route_api_logs.extend(list(logs or []))
        else:
            self.shared_state.routes = list(routes or [])
            self.shared_state.team_summaries = list(summaries or [])
            self.route_api_logs = list(logs or [])
        self.refresh(push_map=True)

        completed_routes = list(routes or [])
        successful = [r.team for r in completed_routes if r.status in {"경로조회성공", "경로요약성공"}]
        partial = [r.team for r in completed_routes if r.status == "부분성공"]
        failed = [f"{r.team}({self._compact_route_status(r.status)})" for r in completed_routes if r.status not in {"경로조회성공", "경로요약성공", "부분성공"}]
        mode_label = "선택팀" if self._route_run_mode == "selected" else "전체팀"
        self.activity_log.add(
            "경로 계획 생성",
            f"{mode_label} / {self.route_option_combo.currentText()} / 성공 {len(successful)}건, 부분성공 {len(partial)}건",
        )
        self._finish_route_controls()
        detail = [f"{mode_label} 분석 {len(completed_routes)}개 팀 중 성공 {len(successful)}개"]
        providers = sorted({str(r.provider or "") for r in completed_routes if str(r.provider or "").strip()})
        if providers:
            detail.append("사용 공급자: " + ", ".join(providers))
        if partial:
            detail.append("부분성공: " + ", ".join(partial))
        if failed:
            detail.append("확인 필요: " + ", ".join(failed))
        detail.append(f"분석모드: {ROUTE_MODE_LABELS.get(self._route_analysis_mode(), '빠른 분석')}")
        evaluated_routes = [route for route in completed_routes if route.status in {"경로조회성공", "경로요약성공", "부분성공"}]
        constraint_violations = RouteConstraintService.evaluate(
            self.shared_state.route_constraints, evaluated_routes, markers=self.shared_state.markers,
        )
        completed_teams = {str(route.team) for route in completed_routes}
        new_findings = [item.to_finding(
            route_id=next((str(route.route_id or "") for route in evaluated_routes if str(route.team) == item.team), "")
        ) for item in constraint_violations]
        self.shared_state.route_constraint_findings = RouteConstraintService.replace_findings_for_teams(
            self.shared_state.route_constraint_findings, completed_teams, new_findings
        )
        overruns = [item for item in constraint_violations if item.phase == "사후 초과"]
        estimates = [item for item in constraint_violations if item.phase in {"예상", "사후 평가"}]
        unassessed = [item for item in constraint_violations if item.phase == "미평가"]
        if overruns:
            detail.append("제약 초과: " + " / ".join(item.message() for item in overruns[:6]))
        if estimates:
            detail.append("조사 포함 총시간: " + " / ".join(item.message() for item in estimates[:6]))
        if unassessed:
            detail.append("조사시간 미평가: " + " / ".join(item.message() for item in unassessed[:6]))
        event = self._record_route_usage(
            "completed", len(completed_routes), f"{mode_label} {len(completed_routes)}개 팀"
        )
        detail.append(
            f"실제 API 요청 {event['actual_requests']}건 · 캐시 {event['cache_hits']}건 · "
            f"재시도 {event['retries']}건 · 대체공급자 {event['fallbacks']}건"
        )
        detail.append("표시팀 드롭박스에서 팀을 선택하면 해당 팀의 지점·경로만 표시됩니다. 전체 비교는 [팀별 비교]에서 확인합니다.")
        QMessageBox.information(self, f"{mode_label} 경로 분석", "\n".join(detail))

    def _on_routes_cancelled(self, routes, logs, summaries, optimized_markers) -> None:
        self._apply_optimized_markers(optimized_markers)
        if self._route_run_mode == "selected":
            self.shared_state.routes = self._merge_by_team(self.shared_state.routes, list(routes or []))
            self.shared_state.team_summaries = self._merge_by_team(self.shared_state.team_summaries, list(summaries or []))
            self.route_api_logs.extend(list(logs or []))
        else:
            self.shared_state.routes = list(routes or [])
            self.shared_state.team_summaries = list(summaries or [])
            self.route_api_logs = list(logs or [])
        completed_routes = list(routes or [])
        evaluated_routes = [route for route in completed_routes if route.status in {"경로조회성공", "경로요약성공", "부분성공"}]
        completed_teams = {str(route.team) for route in completed_routes}
        cancelled_violations = RouteConstraintService.evaluate(
            self.shared_state.route_constraints, evaluated_routes, markers=self.shared_state.markers,
        )
        cancelled_findings = [item.to_finding(
            route_id=next((str(route.route_id or "") for route in evaluated_routes if str(route.team) == item.team), "")
        ) for item in cancelled_violations]
        self.shared_state.route_constraint_findings = RouteConstraintService.replace_findings_for_teams(
            self.shared_state.route_constraint_findings, completed_teams, cancelled_findings
        )
        self.refresh(push_map=True)
        self._finish_route_controls()
        self.activity_log.add("경로 분석 중지", f"완료된 팀 {len(routes or [])}개 결과 보존")
        event = self._record_route_usage("cancelled", len(routes or []), "사용자 중지")
        QMessageBox.information(
            self, "경로 API 분석 중지",
            f"사용자 요청으로 분석을 중지했습니다.\n완료된 {len(routes or [])}개 팀 결과는 보존했습니다.\n"
            f"실제 API 요청 {event['actual_requests']}건 · 캐시 {event['cache_hits']}건",
        )

    def _on_routes_error(self, message: str) -> None:
        event = self._record_route_usage("error", 0, str(message or "경로 분석 오류")[-240:])
        self._finish_route_controls()
        QMessageBox.critical(
            self, "경로 분석 오류",
            f"{message}\n\n실제 API 요청 {event['actual_requests']}건 · 재시도 {event['retries']}건",
        )

    def select_point_id(self, point_id: str) -> None:
        values = [part.strip() for part in str(point_id or "").split(",") if part.strip()]
        if not values:
            return
        wanted = values[0]
        for row in range(self.marker_table.rowCount()):
            item = self.marker_table.item(row, 0)
            if item is not None and str(item.data(Qt.UserRole) or "") == wanted:
                self.marker_table.selectRow(row)
                self.marker_table.scrollToItem(item, QAbstractItemView.PositionAtCenter)
                self.focus_marker_from_table(row)
                return

    def focus_marker_from_table(self, row: int, _column: int = 0) -> None:
        item = self.marker_table.item(row, 0)
        point_id = item.data(Qt.UserRole) if item is not None else None
        if point_id:
            self._run_map_js(
                "window.SunriseFinderMap && window.SunriseFinderMap.focusMarker(%s, true);"
                % json.dumps(str(point_id))
            )

    def focus_route_from_table(self, row: int, _column: int = 0) -> None:
        item = self.route_table.item(row, 0)
        route_id = item.data(Qt.UserRole) if item is not None else None
        if route_id:
            self._run_map_js(
                "window.SunriseFinderMap && window.SunriseFinderMap.focusRoute(%s);"
                % json.dumps(str(route_id))
            )

    def clear_route_focus(self) -> None:
        self.route_table.clearSelection()
        self._run_map_js("window.SunriseFinderMap && window.SunriseFinderMap.clearRouteFocus();")

    def show_team_comparison(self) -> None:
        if not self.shared_state.team_summaries:
            QMessageBox.information(self, "팀별 비교", "먼저 전체팀 또는 선택팀 경로 분석을 실행하세요.")
            return
        rows = []
        for summary in self.shared_state.team_summaries:
            rows.append({
                "team": summary.team,
                "display_team": self._team_display_name(summary.team),
                "point_count": str(summary.marker_count),
                "distance_km": self._distance_km_number(summary.total_distance_m),
                "duration_min": self._duration_minutes_number(summary.total_duration_sec),
                "cost_won": self._money_number(summary.toll_cost),
                "tooltip": (
                    f"상태: {self._compact_route_status(summary.status)}\n"
                    f"최적화: {summary.optimization_method or '-'}"
                ),
            })
        dialog = TeamComparisonDialog(rows, self._select_team_from_comparison, self)
        dialog.exec()

    def _select_team_from_comparison(self, team: str) -> None:
        idx = next(
            (i for i in range(self.route_team_combo.count()) if str(self.route_team_combo.itemData(i)) == str(team)),
            -1,
        )
        if idx >= 0:
            self.route_team_combo.setCurrentIndex(idx)
        route = next((r for r in self.shared_state.routes if str(r.team) == str(team)), None)
        if route is not None:
            self._run_map_js(
                "window.SunriseFinderMap && window.SunriseFinderMap.focusRoute(%s);"
                % json.dumps(str(route.route_id))
            )

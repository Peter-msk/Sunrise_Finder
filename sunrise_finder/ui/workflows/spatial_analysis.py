# -*- coding: utf-8 -*-
"""Top-level business-boundary, buffer, and VWorld spatial-analysis workflow."""
from __future__ import annotations
import copy
from pathlib import Path
from typing import Callable
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QMessageBox, QPushButton, QProgressBar, QSizePolicy, QSpinBox, QSplitter, QTableWidget,
    QToolButton,
    QVBoxLayout, QWidget,
)
from sunrise_finder.constants import SPATIAL_ANALYSIS_COLUMNS, SPATIAL_ANALYSIS_REVIEW_NOTICE
from sunrise_finder.models import FieldSurveyState, MapMarker, OverlayLayer, SpatialAnalysisProfile, VWorldLayerSelection
from sunrise_finder.services.task_coordinator import bind_qthread
from sunrise_finder.services.activity_log import ActivityLog
from sunrise_finder.services.overlay_service import (
    OverlayParseError, dxf_crs_choices, guess_dxf_epsg, load_overlay_features,
    parse_dxf_raw_geometries,
)
from sunrise_finder.services.spatial_analysis_service import (
    ANALYSIS_MODE_BOTH, ANALYSIS_MODE_EXTERNAL, ANALYSIS_MODE_INTERNAL,
    SpatialAnalysisError, SpatialAnalysisService,
)
from sunrise_finder.services.vworld_layer_catalog import VWORLD_LAYER_CATALOG, filter_layer_definitions, layer_categories
from sunrise_finder.services.eia_spatial_presets import (
    SPATIAL_PRESETS, preset_by_id, preset_codes, preset_summary, spatial_profile_for_preset,
)
from sunrise_finder.services.export_service import ExportService
from sunrise_finder.services.spatial_baseline_service import SpatialBaselineService
from sunrise_finder.services.spatial_review_priority import SpatialReviewPriorityService
from sunrise_finder.ui.styles import spatial_page_stylesheet
from sunrise_finder.ui.layout_utils import centered_cell_widget, style_button
from sunrise_finder.ui.workflow_components import WorkflowPageHeader
from sunrise_finder.ui.workflows.map_route_runtime import MapRuntimeMixin
from sunrise_finder.ui.workflows.spatial_analysis_map_payloads import SpatialAnalysisMapPayloadMixin
from sunrise_finder.ui.workflows.spatial_analysis_usage import SpatialAnalysisUsageMixin
from sunrise_finder.ui.workflows.spatial_point_selection_dialog import SpatialPointSelectionDialog
from sunrise_finder.utils.paths import app_base_dir, now_file_stamp, open_folder
from sunrise_finder.workers.spatial_analysis_worker import SpatialAnalysisWorker
class SpatialAnalysisTab(SpatialAnalysisMapPayloadMixin, SpatialAnalysisUsageMixin, MapRuntimeMixin, QWidget):
    """Third top-level tab dedicated to spatial review and survey-point creation."""
    _OVERLAY_COLOR_PALETTE = [
        "#e11d48", "#2563eb", "#16a34a", "#f59e0b", "#7c3aed", "#0891b2",
    ]
    def __init__(
        self,
        shared_state: FieldSurveyState,
        state_changed: Callable[[], None],
        activity_log: ActivityLog | None = None,
        parent=None,
        get_kakao_js_key_callback: Callable[[], str] | None = None,
    ):
        super().__init__(parent)
        self.setProperty("uiPage", "spatial")
        self.setStyleSheet(spatial_page_stylesheet())
        self.shared_state = shared_state
        self.state_changed = state_changed
        self.activity_log = activity_log or ActivityLog()
        self.get_kakao_js_key_callback = get_kakao_js_key_callback or (lambda: "")
        self.worker: SpatialAnalysisWorker | None = None
        self._active_preset_id = "custom"
        self._profile_apply_in_progress = False
        self._running_spatial_profile: SpatialAnalysisProfile | None = None
        self._spatial_profile_render_signature: str | None = None
        self._source_render_signature = None
        self._overlay_render_signature = None
        self._result_render_signature = None
        self._baseline_combo_signature = None
        # MapRuntimeMixin state. Spatial maps intentionally exclude route/photo payloads.
        self.map_content_mode = "spatial"
        self.map_view = None
        self.map_bridge = None
        self.map_server = None
        self.map_ready = False
        self._map_initializing = False
        self._pending_photo_id = ""
        self._map_recovery_attempts = 0
        self._map_payload_hashes: dict[str, str] = {}
        self._pending_map_parts: set[str] = set()
        self._map_push_timer = QTimer(self)
        self._map_push_timer.setSingleShot(True)
        self._map_push_timer.setInterval(450)
        self._map_push_timer.timeout.connect(self._flush_pending_map_push)
        self._thumbnail_inflight: set[str] = set()
        self.page_header = WorkflowPageHeader(
            "03",
            "공간분석",
            "VWorld 정밀지도에서 기준지도·WMS·WFS를 같은 좌표계로 표시하고 분석합니다.",
            "사업구간 대기",
        )
        self.source_combo = QComboBox()
        self.source_combo.setMinimumWidth(190)
        self.source_combo.currentIndexChanged.connect(self._profile_form_changed)
        self.analysis_mode = QComboBox()
        self.analysis_mode.addItem("사업구간 내부", ANALYSIS_MODE_INTERNAL)
        self.analysis_mode.addItem("사업구간 외부 버퍼", ANALYSIS_MODE_EXTERNAL)
        self.analysis_mode.addItem("내부+외부 버퍼", ANALYSIS_MODE_BOTH)
        self.analysis_mode.setCurrentIndex(2)
        self.analysis_mode.setToolTip(
            "내부: 사업구간 안쪽만 분석\n"
            "외부: 사업구간을 제외한 버퍼 띠만 분석\n"
            "내부+외부: 사업구간과 전체 버퍼를 함께 분석"
        )
        self.analysis_mode.currentIndexChanged.connect(self._analysis_mode_changed)
        self.buffer_distance = QDoubleSpinBox()
        self.buffer_distance.setRange(0.01, 100.0)
        self.buffer_distance.setDecimals(2)
        self.buffer_distance.setValue(1.0)
        self.buffer_distance.valueChanged.connect(self._profile_form_changed)
        self.buffer_unit = QComboBox()
        self.buffer_unit.addItems(["km", "m"])
        self.buffer_unit.currentIndexChanged.connect(self._profile_form_changed)
        self.max_features = QSpinBox()
        self.max_features.setRange(10, 1000)
        self.max_features.setValue(1000)
        self.max_features.setSuffix("건/레이어")
        self.max_features.valueChanged.connect(self._profile_form_changed)
        self.overlay_table = QTableWidget(0, 3)
        self.overlay_table.setHorizontalHeaderLabels(["구분", "표시", "제거"])
        self._configure_table(self.overlay_table)
        self.overlay_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.overlay_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.overlay_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.overlay_table.setColumnWidth(1, 42)
        self.overlay_table.setColumnWidth(2, 48)
        self.layer_search = QLineEdit()
        self.layer_search.setPlaceholderText("레이어명·분류·코드 검색")
        self.layer_search.setClearButtonEnabled(True)
        self.layer_search.setMinimumWidth(210)
        self.layer_category = QComboBox()
        self.layer_category.setFixedWidth(124)
        self.layer_category.addItem("전체 분류", "")
        for category in layer_categories():
            self.layer_category.addItem(category, category)
        self.layer_selected_only = QCheckBox("선택 항목만")
        self.layer_filter_count = QLabel()
        self.layer_filter_count.setProperty("uiRole", "hintText")
        self.layer_mode_hint = QLabel("WMS는 지도 표시용이며, 공간분석은 같은 레이어의 WFS를 자동 사용합니다.")
        self.layer_mode_hint.setWordWrap(True)
        self.layer_mode_hint.setProperty("uiRole", "hintText")
        self.layer_filter_reset = QPushButton("검색 초기화")
        style_button(self.layer_filter_reset, role="secondary", width=90)
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(170)
        self.preset_combo.addItem("EIA 프리셋 선택", "")
        for preset in SPATIAL_PRESETS:
            self.preset_combo.addItem(preset.name, preset.preset_id)
        self.btn_add_preset = QPushButton("프리셋 적용")
        style_button(self.btn_add_preset, role="secondary", width=92)
        self.btn_add_preset.clicked.connect(self.apply_spatial_preset)
        self.preset_contract_hint = QLabel(
            "반경은 검토 시작값이며 법정 기준이 아닙니다. 결과와 지도 스타일은 HTML·CSV에 기록됩니다."
        )
        self.preset_contract_hint.setWordWrap(True)
        self.preset_contract_hint.setProperty("uiRole", "hintText")
        self._layer_definitions = list(VWORLD_LAYER_CATALOG)
        self._layer_reorder_pending = False
        self._layer_filter_timer = QTimer(self)
        self._layer_filter_timer.setSingleShot(True)
        self._layer_filter_timer.setInterval(90)
        self._layer_filter_timer.timeout.connect(self._filter_layer_table)
        self._layer_reorder_timer = QTimer(self)
        self._layer_reorder_timer.setSingleShot(True)
        self._layer_reorder_timer.setInterval(120)
        self._layer_reorder_timer.timeout.connect(self._reorder_selected_layers)
        self.layer_table = QTableWidget(len(self._layer_definitions), 3)
        self.layer_table.setHorizontalHeaderLabels(["WMS", "WFS", "레이어"])
        self._configure_table(self.layer_table)
        self.layer_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.layer_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.layer_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.layer_table.setColumnWidth(0, 52)
        self.layer_table.setColumnWidth(1, 52)
        self._populate_layer_table()
        self.layer_search.textChanged.connect(self._schedule_layer_filter)
        self.layer_category.currentIndexChanged.connect(self._schedule_layer_filter)
        self.layer_selected_only.stateChanged.connect(self._schedule_layer_filter)
        self.layer_filter_reset.clicked.connect(self._reset_layer_filter)
        self._filter_layer_table()
        self.result_table = QTableWidget(0, 8)
        self.result_table.setHorizontalHeaderLabels([
            "선택", "레이어", "거리(m)", "교차면적(㎡)", "상태", "판정",
            "검토 우선순위", "최종 확인",
        ])
        self._configure_table(self.result_table)
        self.result_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.result_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.result_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeToContents)
        self.result_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeToContents)
        self.result_table.setColumnWidth(0, 52)
        self.result_table.setColumnWidth(2, 88)
        self.result_table.setColumnWidth(3, 110)
        self.result_table.setColumnWidth(4, 90)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.status_label = QLabel("사업구간 레이어를 추가한 뒤 버퍼를 생성하세요.")
        self.status_label.setProperty("uiRole", "hintText")
        btn_add = QPushButton("구간 추가")
        btn_buffer = QPushButton("버퍼")
        btn_map_apply = QPushButton("지도 적용")
        btn_spatial_points = QPushButton("지점 선택")
        self.btn_analyze = QPushButton("분석 실행")
        self.btn_cancel = QPushButton("중지")
        self.btn_cancel.setEnabled(False)
        btn_reset = QPushButton("초기화")
        btn_points = QPushButton("선택 결과를 조사 지점으로 추가")
        btn_export = QPushButton("결과 CSV")
        self.baseline_combo = QComboBox()
        self.baseline_combo.setMinimumWidth(150)
        self.btn_save_baseline = QPushButton("기준본 저장")
        self.btn_compare_baseline = QPushButton("기준본 비교")
        for button, role, width, expanding in (
            (btn_add, "project", 78, True), (btn_buffer, "project", 72, True),
            (btn_map_apply, "route", 78, True), (btn_spatial_points, "secondary", 78, True),
            (self.btn_analyze, "primary", 78, True), (self.btn_cancel, "danger", 68, True),
            (btn_reset, "secondary", 68, True), (btn_points, "primary", 196, False),
            (btn_export, "export", 88, False),
            (self.btn_save_baseline, "project", 92, False),
            (self.btn_compare_baseline, "secondary", 92, False),
        ):
            style_button(button, role=role, width=width, expanding=expanding)
        btn_add.clicked.connect(self.add_overlay_file)
        btn_buffer.clicked.connect(self.create_buffer)
        btn_map_apply.clicked.connect(self.apply_map_layers)
        btn_spatial_points.clicked.connect(self.select_spatial_map_points)
        self.btn_analyze.clicked.connect(self.start_analysis)
        self.btn_cancel.clicked.connect(self.cancel_analysis)
        btn_reset.clicked.connect(self.reset_spatial_analysis)
        btn_points.clicked.connect(self.add_selected_points)
        btn_export.clicked.connect(self.export_results)
        self.btn_save_baseline.clicked.connect(self.save_spatial_baseline)
        self.btn_compare_baseline.clicked.connect(self.compare_spatial_baseline)
        self.map_widget = QWidget()
        self.map_widget.setObjectName("spatialMapHost")
        self.map_widget.setMinimumWidth(360)
        self.map_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.map_host_layout = QVBoxLayout(self.map_widget)
        self.map_host_layout.setContentsMargins(0, 0, 0, 0)
        self.map_placeholder = QLabel(
            "공간분석 탭을 처음 열 때 VWorld 정밀지도를 불러옵니다.\n"
            "기준지도와 WMS를 같은 OpenLayers 좌표계에서 정합 표시합니다."
        )
        self.map_placeholder.setAlignment(Qt.AlignCenter)
        self.map_placeholder.setProperty("uiRole", "emptyHint")
        self.map_host_layout.addWidget(self.map_placeholder, 1)
        map_box = QGroupBox("공간분석 지도 · VWorld 정밀지도 / WMS")
        map_box.setObjectName("panelBox")
        map_box.setProperty("uiCard", "mapCanvas")
        map_layout = QVBoxLayout(map_box)
        map_layout.setContentsMargins(4, 6, 4, 4)
        map_layout.addWidget(self.map_widget, 1)
        criteria_box = QGroupBox("분석 순서")
        criteria_box.setObjectName("panelBox")
        criteria_box.setProperty("uiCard", "analysisSequence")
        criteria = QGridLayout(criteria_box)
        criteria.setContentsMargins(5, 4, 5, 4)
        criteria.setHorizontalSpacing(6)
        criteria.setVerticalSpacing(4)
        criteria.addWidget(QLabel("사업구간"), 0, 0)
        criteria.addWidget(self.source_combo, 0, 1, 1, 3)
        criteria.addWidget(QLabel("분석 범위"), 0, 4)
        criteria.addWidget(self.analysis_mode, 0, 5, 1, 2)
        criteria.addWidget(QLabel("반경"), 1, 0)
        criteria.addWidget(self.buffer_distance, 1, 1)
        criteria.addWidget(self.buffer_unit, 1, 2)
        criteria.addWidget(QLabel("최대 조회"), 1, 4)
        criteria.addWidget(self.max_features, 1, 5, 1, 2)
        action_buttons = (
            btn_add, btn_buffer, btn_map_apply, btn_spatial_points,
            self.btn_analyze, self.btn_cancel, btn_reset,
        )
        for column, button in enumerate(action_buttons):
            criteria.addWidget(button, 2, column)
            criteria.setColumnStretch(column, 1)
        overlay_box = QGroupBox("사업구간·버퍼·분석 결과 레이어")
        overlay_box.setObjectName("panelBox")
        overlay_box.setProperty("uiCard", "analysisLayers")
        overlay_box.setMinimumWidth(300)
        overlay_layout = QVBoxLayout(overlay_box)
        overlay_layout.setContentsMargins(4, 6, 4, 4)
        overlay_layout.addWidget(self.overlay_table)
        layers_box = QGroupBox("검토 레이어 · WMS 지도표시 / WFS 공간분석")
        layers_box.setObjectName("panelBox")
        layers_box.setProperty("uiCard", "vworldLayerSelector")
        layers_layout = QVBoxLayout(layers_box)
        layers_layout.setContentsMargins(4, 6, 4, 4)
        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(5)
        preset_row.addWidget(QLabel("EIA 프리셋"))
        preset_row.addWidget(self.preset_combo, 1)
        preset_row.addWidget(self.btn_add_preset)
        layers_layout.addLayout(preset_row)
        layers_layout.addWidget(self.preset_contract_hint)
        layer_filter_grid = QGridLayout()
        layer_filter_grid.setContentsMargins(0, 0, 0, 0)
        layer_filter_grid.setSpacing(5)
        layer_filter_grid.addWidget(self.layer_search, 0, 0, 1, 3)
        layer_filter_grid.addWidget(self.layer_category, 0, 3)
        layer_filter_grid.addWidget(self.layer_selected_only, 1, 0)
        layer_filter_grid.addWidget(self.layer_filter_reset, 1, 1)
        layer_filter_grid.addWidget(self.layer_filter_count, 1, 2)
        layers_layout.addLayout(layer_filter_grid)
        layers_layout.addWidget(self.layer_mode_hint)
        layers_layout.addWidget(self.layer_table)
        inputs_splitter = QSplitter(Qt.Horizontal)
        inputs_splitter.addWidget(overlay_box)
        inputs_splitter.addWidget(layers_box)
        inputs_splitter.setSizes([300, 720])
        inputs_splitter.setStretchFactor(0, 0)
        inputs_splitter.setStretchFactor(1, 1)
        inputs_splitter.setChildrenCollapsible(False)
        results_box = QGroupBox("분석 결과")
        results_box.setObjectName("panelBox")
        results_box.setProperty("uiCard", "analysisResults")
        results_layout = QVBoxLayout(results_box)
        results_layout.setContentsMargins(4, 6, 4, 4)
        results_layout.addWidget(self.result_table, 1)
        result_buttons = QHBoxLayout()
        result_buttons.addWidget(btn_points)
        result_buttons.addWidget(btn_export)
        result_buttons.addStretch(1)
        result_buttons.addWidget(QLabel("기준본"))
        result_buttons.addWidget(self.baseline_combo)
        result_buttons.addWidget(self.btn_save_baseline)
        result_buttons.addWidget(self.btn_compare_baseline)
        results_layout.addLayout(result_buttons)
        right_splitter = QSplitter(Qt.Vertical)
        right_splitter.addWidget(inputs_splitter)
        right_splitter.addWidget(results_box)
        right_splitter.setSizes([380, 340])
        right_splitter.setStretchFactor(0, 1)
        right_splitter.setStretchFactor(1, 1)
        right_splitter.setChildrenCollapsible(False)
        right_panel = QWidget()
        right_panel.setMinimumWidth(650)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(4, 0, 0, 0)
        right_layout.setSpacing(4)
        right_layout.addWidget(criteria_box, 0)
        right_layout.addWidget(right_splitter, 1)
        progress_row = QHBoxLayout()
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.status_label, 2)
        right_layout.addLayout(progress_row)
        main_splitter = QSplitter(Qt.Horizontal)
        main_splitter.addWidget(map_box)
        main_splitter.addWidget(right_panel)
        main_splitter.setSizes([660, 720])
        main_splitter.setStretchFactor(0, 1)
        main_splitter.setStretchFactor(1, 1)
        main_splitter.setChildrenCollapsible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        layout.addWidget(self.page_header)
        layout.addWidget(main_splitter, 1)
        self.refresh(push_map=False)

    def _restore_spatial_profile(self) -> None:
        profile = getattr(self.shared_state, "spatial_analysis_profile", None) or SpatialAnalysisProfile()
        signature = repr(profile)
        if signature == self._spatial_profile_render_signature:
            return
        self._spatial_profile_render_signature = signature
        if not profile.analysis_mode or profile.preset_id == "unrecorded":
            self._active_preset_id = "custom"
            return
        self._profile_apply_in_progress = True
        try:
            mode_index = self.analysis_mode.findData(profile.analysis_mode)
            if mode_index >= 0:
                self.analysis_mode.setCurrentIndex(mode_index)
            distance = max(0.01, float(profile.buffer_distance_m or 0.0))
            if distance >= 1000.0:
                self.buffer_unit.setCurrentIndex(self.buffer_unit.findText("km"))
                self.buffer_distance.setValue(min(100.0, distance / 1000.0))
            else:
                self.buffer_unit.setCurrentIndex(self.buffer_unit.findText("m"))
                self.buffer_distance.setValue(distance)
            self.max_features.setValue(max(10, min(1000, int(profile.max_features_per_layer or 1000))))
            preset_index = self.preset_combo.findData(profile.preset_id)
            if preset_index >= 0:
                self.preset_combo.setCurrentIndex(preset_index)
            if profile.source_layer_id:
                source_index = self.source_combo.findData(profile.source_layer_id)
                if source_index >= 0:
                    self.source_combo.setCurrentIndex(source_index)
            self._active_preset_id = profile.preset_id if preset_by_id(profile.preset_id) else "custom"
        finally:
            self._profile_apply_in_progress = False

    def _analysis_mode_changed(self, *_args) -> None:
        mode = str(self.analysis_mode.currentData() or ANALYSIS_MODE_BOTH)
        labels = {
            ANALYSIS_MODE_INTERNAL: "사업구간 내부",
            ANALYSIS_MODE_EXTERNAL: "사업구간 외부 버퍼",
            ANALYSIS_MODE_BOTH: "내부+외부 버퍼",
        }
        self.status_label.setText(f"분석 범위: {labels.get(mode, mode)}")
        self._profile_form_changed()
        if self.map_ready:
            import json
            self._run_map_js(
                "window.SunriseFinderMap && window.SunriseFinderMap.setAnalysisMode(%s);"
                % json.dumps(mode, ensure_ascii=False)
            )

    def _profile_form_changed(self, *_args) -> None:
        if self._profile_apply_in_progress:
            return
        self._active_preset_id = "custom"
        if hasattr(self, "shared_state") and hasattr(self, "max_features"):
            self.shared_state.spatial_analysis_profile = self._current_spatial_profile()

    def _current_spatial_profile(self) -> SpatialAnalysisProfile:
        preset = preset_by_id(self._active_preset_id)
        selections = self._selected_layers()
        style_codes = {
            row.code: str(next((item.style_code for item in self._layer_definitions if item.code == row.code), ""))
            for row in selections
        }
        return SpatialAnalysisProfile(
            preset_id=preset.preset_id if preset else "custom",
            preset_name=preset.name if preset else "사용자 설정",
            source_layer_id=str(self.source_combo.currentData() or ""),
            analysis_mode=str(self.analysis_mode.currentData() or ANALYSIS_MODE_BOTH),
            buffer_distance_m=self._buffer_meters(),
            max_features_per_layer=int(self.max_features.value()),
            selected_layer_codes=[row.code for row in selections],
            result_fields=list(preset.result_fields if preset else SPATIAL_ANALYSIS_COLUMNS),
            map_style_codes=style_codes,
            map_style_policy=preset.map_style_policy if preset else "번들 VWorld 카탈로그의 레이어별 style_code 사용",
            report_format=preset.report_format if preset else "HTML 분석조건 안내 + CSV 조건 열",
            review_notice=preset.review_notice if preset else SPATIAL_ANALYSIS_REVIEW_NOTICE,
        )

    def _set_analysis_controls_enabled(self, enabled: bool) -> None:
        for widget in (
            self.source_combo, self.analysis_mode, self.buffer_distance,
            self.buffer_unit, self.max_features, self.preset_combo,
            self.btn_add_preset, self.layer_table,
        ):
            widget.setEnabled(enabled)
    def select_spatial_map_points(self) -> None:
        markers = [marker for marker in self.shared_state.markers if marker.x and marker.y]
        if not markers:
            QMessageBox.information(
                self,
                "선택할 지점 없음",
                "주소·좌표 변환 탭에서 결과를 통합 지점으로 반영한 뒤 다시 실행하세요.",
            )
            return
        selected = {int(value) for value in getattr(self.shared_state, "spatial_marker_ids", [])}
        dialog = SpatialPointSelectionDialog(markers, selected, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self.shared_state.spatial_marker_ids = dialog.selected_ids()
        self.activity_log.add("공간분석 지도 지점 선택", f"{len(self.shared_state.spatial_marker_ids)}건")
        self._notify_state_changed()
        self.status_label.setText(
            f"공간분석 지도에 지점 {len(self.shared_state.spatial_marker_ids)}건을 표시합니다."
        )
    def reset_spatial_analysis(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.warning(self, "분석 진행 중", "분석을 중지한 뒤 초기화하세요.")
            return
        answer = QMessageBox.question(
            self,
            "공간분석 초기화",
            "버퍼, 분석 결과, WMS/WFS 선택, 공간분석 지도 지점 선택을 초기화합니다.\n"
            "원본 사업구간, 주소 지점, 경로, 사진은 삭제하지 않습니다. 계속할까요?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.shared_state.overlays = [
            layer for layer in self.shared_state.overlays
            if layer.analysis_role not in {"buffer", "vworld_result"}
        ]
        self.shared_state.vworld_layers = []
        self.shared_state.spatial_results = []
        self.shared_state.spatial_marker_ids = []
        for row in range(self.layer_table.rowCount()):
            for column in (0, 1):
                checkbox = self.layer_table.cellWidget(row, column)
                if isinstance(checkbox, QCheckBox):
                    checkbox.blockSignals(True)
                    checkbox.setChecked(False)
                    checkbox.blockSignals(False)
        self.analysis_mode.setCurrentIndex(2)
        self.buffer_distance.setValue(1.0)
        self.buffer_unit.setCurrentText("km")
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self._reset_layer_filter()
        self._notify_state_changed()
        self.status_label.setText("공간분석 설정과 결과를 초기화했습니다.")
        self.activity_log.add("공간분석 초기화", "버퍼·결과·레이어 선택·지도 지점 선택 초기화")
    def add_overlay_file(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "사업구간 파일 선택",
            str(app_base_dir()),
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
            except Exception as exc:
                QMessageBox.critical(self, "DXF 읽기 오류", f"예상치 못한 오류: {exc}")
                return
            guessed = guess_dxf_epsg(raw_entities)
            choices = dxf_crs_choices()
            labels = [item[0] for item in choices]
            default_idx = next((idx for idx, (_label, code) in enumerate(choices) if code == guessed), 0)
            picked_label, ok = QInputDialog.getItem(
                self,
                "DXF 좌표계 선택",
                "DXF 파일은 좌표계 정보가 없습니다.\n"
                f"자동추정: {guessed or '판별 실패'}\n실제 CAD 좌표계를 선택하세요.",
                labels,
                default_idx,
                False,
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
            QMessageBox.warning(self, "형상 없음", "파일에서 분석할 형상을 찾지 못했습니다.")
            return
        vertex_count = sum(len(feature.get("coordinates", []) or []) for feature in features)
        layer_index = len(self.shared_state.overlays)
        layer = OverlayLayer(
            layer_id=f"OV{layer_index + 1}_{now_file_stamp()}",
            name=path.stem,
            source_format=source_format,
            source_path=str(path),
            color=self._OVERLAY_COLOR_PALETTE[layer_index % len(self._OVERLAY_COLOR_PALETTE)],
            coordinate_system_used=crs_used,
            analysis_role=(
                "project_boundary"
                if not any(item.analysis_role == "project_boundary" for item in self.shared_state.overlays)
                else "reference"
            ),
            feature_count=len(features),
            vertex_count=vertex_count,
            features=features,
        )
        self.shared_state.overlays.append(layer)
        self.activity_log.add("사업구간 추가", f"'{layer.name}' ({source_format}) 형상 {len(features)}건")
        self._notify_state_changed()
        self.source_combo.setCurrentIndex(max(0, self.source_combo.findData(layer.layer_id)))
        QMessageBox.information(
            self,
            "사업구간 추가 완료",
            f"'{layer.name}'을 공간분석 탭에 추가했습니다.\n형상 {len(features)}건, 정점 {vertex_count}개.",
        )
    def refresh_overlay_table(self) -> None:
        signature = tuple(
            (layer.layer_id, layer.name, layer.source_format, bool(layer.visible),
             layer.coordinate_system_used, layer.analysis_role, layer.source_layer_id,
             float(layer.buffer_distance or 0.0), int(layer.feature_count or 0), int(layer.vertex_count or 0))
            for layer in self.shared_state.overlays
        )
        if signature == self._overlay_render_signature:
            return
        self._overlay_render_signature = signature
        self.overlay_table.setUpdatesEnabled(False)
        self.overlay_table.setRowCount(0)
        role_labels = {
            "project_boundary": "사업구간", "buffer": "버퍼",
            "vworld_result": "분석결과", "reference": "참고",
        }
        for row, layer in enumerate(self.shared_state.overlays):
            self.overlay_table.insertRow(row)
            label = role_labels.get(layer.analysis_role, "참고")
            display = f"{label} · {layer.name}" if layer.name and layer.name != label else label
            name_item = self._item(display)
            detail = layer.source_format + (f" · {layer.coordinate_system_used}" if layer.coordinate_system_used else "")
            name_item.setToolTip(f"{layer.name}\n{detail}\n형상 {layer.feature_count}건 · 정점 {layer.vertex_count}개")
            self.overlay_table.setItem(row, 0, name_item)
            visible = QCheckBox()
            visible.setChecked(layer.visible)
            visible.stateChanged.connect(lambda _state, lid=layer.layer_id: self.toggle_overlay_visibility(lid))
            self.overlay_table.setCellWidget(row, 1, centered_cell_widget(visible))

            remove = QToolButton()
            remove.setText("삭제")
            remove.setToolTip(f"'{display}' 레이어를 삭제합니다.")
            remove.setFixedSize(36, 20)
            remove.setStyleSheet("QToolButton{padding:0;margin:0;border:1px solid #AFC6DB;"
                                 "border-radius:4px;background:#FFF;color:#12324A;font-weight:700}"
                                 "QToolButton:hover{border-color:#0E6BA8;background:#F1F7FD}")
            remove.clicked.connect(lambda _checked=False, lid=layer.layer_id: self.remove_overlay(lid))
            self.overlay_table.setCellWidget(row, 2, centered_cell_widget(remove, (0, 0, 0, 0)))
            self.overlay_table.setRowHeight(row, 24)
        self.overlay_table.setUpdatesEnabled(True)
    def toggle_overlay_visibility(self, layer_id: str) -> None:
        for layer in self.shared_state.overlays:
            if layer.layer_id == layer_id:
                layer.visible = not layer.visible
                break
        self._schedule_map_push("overlays")
    def remove_overlay(self, layer_id: str) -> None:
        layer_by_id = {layer.layer_id: layer for layer in self.shared_state.overlays}
        target = layer_by_id.get(layer_id)
        if target is None:
            return
        remove_ids = {layer_id}
        changed = True
        while changed:
            changed = False
            for layer in self.shared_state.overlays:
                if layer.source_layer_id in remove_ids and layer.layer_id not in remove_ids:
                    remove_ids.add(layer.layer_id)
                    changed = True
        removed_layers = [
            layer for layer in self.shared_state.overlays if layer.layer_id in remove_ids
        ]
        removed_result_codes = {
            layer.layer_id[3:]
            for layer in removed_layers
            if layer.analysis_role == "vworld_result" and layer.layer_id.startswith("VW_")
        }
        self.shared_state.overlays = [
            layer for layer in self.shared_state.overlays if layer.layer_id not in remove_ids
        ]
        if target.analysis_role == "project_boundary":
            self.shared_state.spatial_results = [
                result for result in self.shared_state.spatial_results
                if result.source_layer_id != target.layer_id
                and result.vworld_layer_code not in removed_result_codes
            ]
        elif removed_result_codes:
            self.shared_state.spatial_results = [
                result for result in self.shared_state.spatial_results
                if result.vworld_layer_code not in removed_result_codes
            ]
        elif target.analysis_role == "buffer":
            if removed_result_codes:
                self.shared_state.spatial_results = [
                    result for result in self.shared_state.spatial_results
                    if result.vworld_layer_code not in removed_result_codes
                ]
        self.status_label.setText(f"레이어 삭제: {target.name or target.analysis_role}")
        self.activity_log.add("공간분석 레이어 삭제", f"{target.analysis_role} · {target.name}")
        self._notify_state_changed()
    def _populate_layer_table(self) -> None:
        selected_by_code = {item.code: item for item in self.shared_state.vworld_layers}
        for row, definition in enumerate(self._layer_definitions):
            selected = selected_by_code.get(definition.code)
            visible = QCheckBox()
            visible.setToolTip(f"지도에 WMS로 표시: {definition.wms_code}")
            visible.setEnabled(definition.supports_wms)
            visible.setChecked(bool(selected and selected.visible and definition.supports_wms))
            analyze = QCheckBox()
            analyze.setToolTip(f"공간분석에 WFS로 사용: {definition.wfs_code}")
            analyze.setEnabled(definition.supports_wfs)
            analyze.setChecked(bool(selected and selected.analysis_enabled and definition.supports_wfs))
            visible.stateChanged.connect(self._on_layer_selection_changed)
            analyze.stateChanged.connect(self._on_layer_selection_changed)
            self.layer_table.setCellWidget(row, 0, visible)
            self.layer_table.setCellWidget(row, 1, analyze)
            name_item = self._item(definition.name)
            tooltip = (
                f"{definition.name}\n분류: {definition.category}\n"
                f"WMS: {definition.wms_code or '미지원'} / 스타일: {definition.style_code or '기본스타일'}\n"
                f"WFS: {definition.wfs_code or '미지원'}"
            )
            if definition.note:
                tooltip += f"\n{definition.note}"
            name_item.setToolTip(tooltip)
            self.layer_table.setItem(row, 2, name_item)

    def apply_spatial_preset(self) -> None:
        preset_id = str(self.preset_combo.currentData() or "")
        preset = preset_by_id(preset_id)
        if preset is None:
            QMessageBox.information(self, "EIA 프리셋", "적용할 프리셋을 선택하세요.")
            return
        codes = preset_codes(preset_id)
        if not codes:
            QMessageBox.warning(self, "EIA 프리셋", "현재 VWorld 카탈로그에서 사용할 수 있는 레이어가 없습니다.")
            return
        self._profile_apply_in_progress = True
        changed = 0
        try:
            for row, definition in enumerate(self._layer_definitions):
                if definition.code not in codes:
                    continue
                for column, supported in ((0, definition.supports_wms), (1, definition.supports_wfs)):
                    checkbox = self.layer_table.cellWidget(row, column)
                    if isinstance(checkbox, QCheckBox) and supported and not checkbox.isChecked():
                        checkbox.blockSignals(True)
                        checkbox.setChecked(True)
                        checkbox.blockSignals(False)
                        changed += 1
            mode_index = self.analysis_mode.findData(preset.analysis_mode)
            if mode_index >= 0:
                self.analysis_mode.setCurrentIndex(mode_index)
            distance = float(preset.buffer_distance_m)
            unit_index = self.buffer_unit.findText("km" if distance >= 1000.0 else "m")
            if unit_index >= 0:
                self.buffer_unit.setCurrentIndex(unit_index)
            self.buffer_distance.setValue(distance / 1000.0 if distance >= 1000.0 else distance)
            self._active_preset_id = preset_id
            self.shared_state.vworld_layers = self._selected_layers()
            profile = spatial_profile_for_preset(preset_id)
            if profile is not None:
                profile.source_layer_id = str(self.source_combo.currentData() or "")
                profile.max_features_per_layer = int(self.max_features.value())
                profile.selected_layer_codes = [row.code for row in self.shared_state.vworld_layers]
                profile.map_style_codes = {
                    row.code: next((item.style_code for item in self._layer_definitions if item.code == row.code), "")
                    for row in self.shared_state.vworld_layers
                }
                self.shared_state.spatial_analysis_profile = profile
        finally:
            self._profile_apply_in_progress = False
        self._filter_layer_table()
        self._schedule_map_push("vworldLayers")
        summary = preset_summary(preset_id)
        self.status_label.setText(
            f"{preset.name} · WFS {summary['wfs']}개 · 신규 선택 {changed}개 · "
            f"{float(summary['buffer_distance_m']):g}m 검토 시작값(법정 기준 아님)"
        )
        self.activity_log.add("공간분석 프리셋", f"{preset.name} · WFS {summary['wfs']}개 · 시작값 {float(summary['buffer_distance_m']):g}m")
        self.state_changed()

    def _schedule_layer_filter(self, *_args) -> None:
        self._layer_filter_timer.start()

    def _on_layer_selection_changed(self, *_args) -> None:
        # 연속 체크 시 필터/행 재구성을 매번 수행하지 않고 마지막 상태만 반영한다.
        self._profile_form_changed()
        self._schedule_layer_filter()
        self._layer_reorder_pending = True
        self._layer_reorder_timer.start()

    def _reorder_selected_layers(self) -> None:
        self._layer_reorder_pending = False
        states: dict[str, tuple[bool, bool]] = {}
        for row, definition in enumerate(self._layer_definitions):
            wms = self.layer_table.cellWidget(row, 0)
            wfs = self.layer_table.cellWidget(row, 1)
            states[definition.code] = (
                isinstance(wms, QCheckBox) and wms.isChecked(),
                isinstance(wfs, QCheckBox) and wfs.isChecked(),
            )
        order = {definition.code: index for index, definition in enumerate(VWORLD_LAYER_CATALOG)}
        self._layer_definitions.sort(
            key=lambda definition: (
                0 if any(states.get(definition.code, (False, False))) else 1,
                order.get(definition.code, 9999),
            )
        )
        self.layer_table.setRowCount(len(self._layer_definitions))
        for row, definition in enumerate(self._layer_definitions):
            selected_wms, selected_wfs = states.get(definition.code, (False, False))
            visible = QCheckBox()
            visible.setToolTip(f"지도에 WMS로 표시: {definition.wms_code}")
            visible.setEnabled(definition.supports_wms)
            visible.setChecked(selected_wms and definition.supports_wms)
            analyze = QCheckBox()
            analyze.setToolTip(f"공간분석에 WFS로 사용: {definition.wfs_code}")
            analyze.setEnabled(definition.supports_wfs)
            analyze.setChecked(selected_wfs and definition.supports_wfs)
            visible.stateChanged.connect(self._on_layer_selection_changed)
            analyze.stateChanged.connect(self._on_layer_selection_changed)
            self.layer_table.setCellWidget(row, 0, visible)
            self.layer_table.setCellWidget(row, 1, analyze)
            item = self._item(definition.name)
            item.setToolTip(
                f"{definition.name}\n분류: {definition.category}\n"
                f"WMS: {definition.wms_code or '미지원'} / WFS: {definition.wfs_code or '미지원'}"
            )
            self.layer_table.setItem(row, 2, item)
        self._filter_layer_table()
        self.layer_table.scrollToTop()

    def _reset_layer_filter(self) -> None:
        for widget in (self.layer_search, self.layer_category, self.layer_selected_only):
            widget.blockSignals(True)
        try:
            self.layer_search.clear()
            self.layer_category.setCurrentIndex(0)
            self.layer_selected_only.setChecked(False)
        finally:
            for widget in (self.layer_search, self.layer_category, self.layer_selected_only):
                widget.blockSignals(False)
        self._layer_filter_timer.stop()
        self._filter_layer_table()

    def _filter_layer_table(self, *_args) -> None:
        selected_codes: set[str] = set()
        for row, definition in enumerate(self._layer_definitions):
            visible = self.layer_table.cellWidget(row, 0)
            analyze = self.layer_table.cellWidget(row, 1)
            if (isinstance(visible, QCheckBox) and visible.isChecked()) or (
                isinstance(analyze, QCheckBox) and analyze.isChecked()
            ):
                selected_codes.add(definition.code)
        matched_codes = {
            definition.code
            for definition in filter_layer_definitions(
                self._layer_definitions,
                query=self.layer_search.text(),
                category=str(self.layer_category.currentData() or ""),
                selected_codes=selected_codes,
                selected_only=self.layer_selected_only.isChecked(),
            )
        }
        for row, definition in enumerate(self._layer_definitions):
            self.layer_table.setRowHidden(row, definition.code not in matched_codes)
        self.layer_filter_count.setText(f"{len(matched_codes)}/{len(self._layer_definitions)}개")

    def _selected_layers(self) -> list[VWorldLayerSelection]:
        rows: list[VWorldLayerSelection] = []
        for row, definition in enumerate(self._layer_definitions):
            visible = self.layer_table.cellWidget(row, 0)
            analyze = self.layer_table.cellWidget(row, 1)
            if not isinstance(visible, QCheckBox) or not isinstance(analyze, QCheckBox):
                continue
            if visible.isChecked() or analyze.isChecked():
                rows.append(VWorldLayerSelection(
                    code=definition.code,
                    name=definition.name,
                    category=definition.category,
                    visible=visible.isChecked(),
                    analysis_enabled=analyze.isChecked(),
                    opacity=0.55,
                ))
        return rows

    def refresh_sources(self) -> None:
        rows = tuple(
            (layer.layer_id, layer.name)
            for layer in self.shared_state.overlays
            if layer.analysis_role not in {"buffer", "vworld_result"}
        )
        if rows == self._source_render_signature:
            return
        self._source_render_signature = rows
        current = self.source_combo.currentData()
        was_blocked = self.source_combo.blockSignals(True)
        self.source_combo.setUpdatesEnabled(False)
        try:
            self.source_combo.clear()
            for layer_id, name in rows:
                self.source_combo.addItem(name, layer_id)
            if current:
                index = self.source_combo.findData(current)
                if index >= 0:
                    self.source_combo.setCurrentIndex(index)
        finally:
            self.source_combo.setUpdatesEnabled(True)
            self.source_combo.blockSignals(was_blocked)

    def _source_layer(self):
        layer_id = self.source_combo.currentData()
        return next((layer for layer in self.shared_state.overlays if layer.layer_id == layer_id), None)

    def _buffer_meters(self) -> float:
        value = float(self.buffer_distance.value())
        return value * 1000.0 if self.buffer_unit.currentText() == "km" else value

    def _buffer_for_source(self, source_id: str):
        return next(
            (
                layer for layer in self.shared_state.overlays
                if layer.analysis_role == "buffer" and layer.source_layer_id == source_id
            ),
            None,
        )

    def create_buffer(self) -> None:
        source = self._source_layer()
        if source is None:
            QMessageBox.warning(self, "사업구간 필요", "먼저 사업구간을 추가하세요.")
            return
        try:
            source.analysis_role = "project_boundary"
            distance = self._buffer_meters()
            result = SpatialAnalysisService.create_buffer_layer(
                source, distance, f"BUF_{source.layer_id}_{int(distance)}"
            )
        except SpatialAnalysisError as exc:
            QMessageBox.critical(self, "버퍼 생성 오류", str(exc))
            return
        self.shared_state.overlays = [
            layer for layer in self.shared_state.overlays
            if not (layer.analysis_role == "buffer" and layer.source_layer_id == source.layer_id)
        ]
        self.shared_state.overlays.append(result.layer)
        self.status_label.setText(f"버퍼 {distance:g}m 생성 · 면적 {result.area_sqm:,.1f}㎡")
        self.activity_log.add("공간 버퍼 생성", f"{source.name} · {distance:g}m")
        self._notify_state_changed()

    def apply_map_layers(self) -> None:
        self.shared_state.vworld_layers = self._selected_layers()
        self._notify_state_changed()
        visible_count = sum(1 for item in self.shared_state.vworld_layers if item.visible)
        analysis_count = sum(1 for item in self.shared_state.vworld_layers if item.analysis_enabled)
        if visible_count:
            self.status_label.setText(
                f"VWorld WMS {visible_count}개 표시 요청 · WFS 분석 {analysis_count}개 선택"
            )
        else:
            self.status_label.setText(f"지도 표시 없음 · WFS 분석 {analysis_count}개 선택")

    def on_map_log(self, message: str) -> None:
        text = str(message or "").strip()
        if not text.startswith("WMS "):
            return
        self.status_label.setText(text)
        if "실패" in text or "오류" in text:
            self.page_header.set_status("WMS 표시 확인 필요", "warning")
        elif "표시" in text or "적용" in text:
            self.page_header.set_status("WMS 레이어 표시", "success")

    def start_analysis(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        source = self._source_layer()
        if source is None:
            QMessageBox.warning(self, "사업구간 필요", "사업구간 레이어를 선택하세요.")
            return
        analysis_mode = str(self.analysis_mode.currentData() or ANALYSIS_MODE_BOTH)
        analysis_layer = source
        if analysis_mode in {ANALYSIS_MODE_EXTERNAL, ANALYSIS_MODE_BOTH}:
            analysis_layer = self._buffer_for_source(source.layer_id)
            if analysis_layer is None:
                self.create_buffer()
                analysis_layer = self._buffer_for_source(source.layer_id)
            if analysis_layer is None:
                return
        selected_rows = self._selected_layers()
        selections = [item for item in selected_rows if item.analysis_enabled]
        auto_paired = 0
        if not selections:
            # WMS는 지도 이미지이고 공간 교차 판정에는 좌표 형상이 필요하다.
            # 사용자가 WMS만 선택한 경우 같은 서비스 코드의 WFS를 자동으로 분석에 포함한다.
            visible_codes = {item.code for item in selected_rows if item.visible}
            for row, definition in enumerate(self._layer_definitions):
                if definition.code not in visible_codes or not definition.wfs_code:
                    continue
                analyze = self.layer_table.cellWidget(row, 1)
                if isinstance(analyze, QCheckBox) and not analyze.isChecked():
                    analyze.setChecked(True)
                    auto_paired += 1
            selected_rows = self._selected_layers()
            selections = [item for item in selected_rows if item.analysis_enabled]
        if not selections:
            QMessageBox.warning(
                self,
                "WFS 분석 레이어 필요",
                "WMS는 지도 이미지라 교차·거리 계산을 할 수 없습니다.\n"
                "WFS 열에서 분석할 레이어를 선택하세요.",
            )
            return
        self.shared_state.vworld_layers = selected_rows
        self.shared_state.spatial_analysis_profile = self._current_spatial_profile()
        self._running_spatial_profile = copy.deepcopy(self.shared_state.spatial_analysis_profile)
        if auto_paired:
            self.status_label.setText(f"WMS 선택 {auto_paired}개에 대응하는 WFS를 자동으로 분석에 포함했습니다.")
        self.btn_analyze.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setRange(0, len(selections))
        self.progress.setValue(0)
        self._set_analysis_controls_enabled(False)
        self.worker = SpatialAnalysisWorker(
            source, analysis_layer, selections, self.max_features.value(), analysis_mode, self
        )
        self.worker.progress.connect(self._on_progress)
        self.worker.completed.connect(self._on_completed)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(self._worker_finished)
        bind_qthread(self.worker, "spatial_analysis", total=len(selections))
        self.worker.start()

    def cancel_analysis(self) -> None:
        if self.worker is not None:
            self.worker.request_cancel()
            self.status_label.setText("현재 레이어 완료 후 분석을 중지합니다.")

    def _on_progress(self, current: int, total: int, name: str) -> None:
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(max(0, current - 1))
        self.status_label.setText(f"{current}/{total} {name} 조회·교차 분석 중")

    def _apply_analysis_output(self, results, layers, label: str) -> None:
        old_added = {result.result_id: result.added_to_points for result in self.shared_state.spatial_results}
        old_selected = {result.result_id: bool(getattr(result, "selected", True)) for result in self.shared_state.spatial_results}
        for row in results:
            row.added_to_points = old_added.get(row.result_id, row.added_to_points)
            row.selected = old_selected.get(row.result_id, True)
        self.shared_state.spatial_results = list(results)
        self.shared_state.overlays = [
            layer for layer in self.shared_state.overlays if layer.analysis_role != "vworld_result"
        ]
        self.shared_state.overlays.extend(list(layers))
        self._notify_state_changed()
        self.status_label.setText(f"{label} · 결과 {len(results)}건 · 형상 레이어 {len(layers)}개")
        self.activity_log.add("VWorld 공간분석", f"결과 {len(results)}건")

    def _on_completed(self, results, layers) -> None:
        self.progress.setValue(self.progress.maximum())
        if self._running_spatial_profile is not None:
            self.shared_state.spatial_analysis_profile = copy.deepcopy(self._running_spatial_profile)
        self._apply_analysis_output(results, layers, "공간분석 완료")
        event = self._record_spatial_usage(
            "completed", len(results), len(layers), f"결과 {len(results)}건 / 결과레이어 {len(layers)}개"
        )
        self.status_label.setText(
            self.status_label.text() + f" · 실제호출 {event['actual_requests']} · 캐시 {event['cache_hits']}"
        )

    def _on_cancelled(self, results, layers) -> None:
        if self._running_spatial_profile is not None:
            self.shared_state.spatial_analysis_profile = copy.deepcopy(self._running_spatial_profile)
        self._apply_analysis_output(results, layers, "사용자 중지 · 완료 결과 보존")
        event = self._record_spatial_usage("cancelled", len(results), len(layers), "사용자 중지")
        self.status_label.setText(
            self.status_label.text() + f" · 실제호출 {event['actual_requests']} · 캐시 {event['cache_hits']}"
        )

    def _on_failed(self, message: str) -> None:
        event = self._record_spatial_usage("error", 0, 0, str(message or "공간분석 오류")[-240:])
        QMessageBox.critical(
            self, "VWorld 공간분석 오류",
            f"{message}\n\n실제 API 요청 {event['actual_requests']}건 · 재시도 {event['retries']}건",
        )
        self.status_label.setText("공간분석 실패")

    def _worker_finished(self) -> None:
        self.btn_analyze.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self._set_analysis_controls_enabled(True)
        self._running_spatial_profile = None
        self.worker = None

    def refresh_results(self) -> None:
        signature = tuple(
            (result.result_id, bool(getattr(result, "selected", True)), result.vworld_layer_name,
             round(float(result.distance_m or 0.0), 3), round(float(result.intersection_area_sqm or 0.0), 3),
             result.status, result.relation, result.feature_name, bool(result.added_to_points))
            for result in self.shared_state.spatial_results
        )
        if signature == self._result_render_signature:
            return
        self._result_render_signature = signature
        self.result_table.setUpdatesEnabled(False)
        self.result_table.setRowCount(0)
        for row_index, result in enumerate(self.shared_state.spatial_results):
            self.result_table.insertRow(row_index)
            review = SpatialReviewPriorityService.assess(result)
            check = QCheckBox()
            check.setChecked(bool(getattr(result, "selected", True)))
            check.setToolTip("체크한 결과 형상만 지도에 표시하고 조사 지점 추가 대상으로 사용합니다.")
            check.stateChanged.connect(
                lambda state, rid=result.result_id: self._on_result_selection_changed(rid, state)
            )
            self.result_table.setCellWidget(row_index, 0, check)
            values = [
                result.vworld_layer_name,
                f"{result.distance_m:.1f}",
                f"{result.intersection_area_sqm:.1f}",
                result.status,
                result.relation,
                review.label,
                review.review_status,
            ]
            for column, value in enumerate(values, start=1):
                item = self._item(value, column in {2, 3, 4})
                if column == 1:
                    item.setToolTip(
                        f"대상: {result.feature_name or '-'}\n"
                        f"코드: {result.vworld_layer_code}\n결과ID: {result.result_id}"
                    )
                elif column == 6:
                    item.setToolTip(review.rationale)
                elif column == 7:
                    item.setToolTip("공간분석은 검토 우선순위만 제시합니다. 환경영향 여부의 최종 판정은 담당자가 확인해야 합니다.")
                self.result_table.setItem(row_index, column, item)
        self.result_table.setUpdatesEnabled(True)

    def _on_result_selection_changed(self, result_id: str, state: int) -> None:
        selected = state == Qt.Checked
        for result in self.shared_state.spatial_results:
            if result.result_id == result_id:
                result.selected = selected
                break
        self._schedule_map_push("overlays")
        visible = sum(bool(getattr(result, "selected", True)) for result in self.shared_state.spatial_results)
        self.status_label.setText(f"분석 결과 지도 표시 {visible}/{len(self.shared_state.spatial_results)}건")
        callback = getattr(self, "state_changed", None)
        if callable(callback):
            callback()

    def refresh_baselines(self) -> None:
        rows = tuple((item.baseline_id, item.name, item.created_at, item.result_count) for item in getattr(self.shared_state, "spatial_baselines", []))
        if rows == self._baseline_combo_signature:
            return
        self._baseline_combo_signature = rows
        current = self.baseline_combo.currentData()
        self.baseline_combo.blockSignals(True)
        self.baseline_combo.clear()
        self.baseline_combo.addItem("기준본 선택", "")
        for baseline_id, name, created_at, count in rows:
            label = f"{name} · {count}건"
            self.baseline_combo.addItem(label, baseline_id)
            self.baseline_combo.setItemData(self.baseline_combo.count() - 1, created_at, Qt.ToolTipRole)
        if current:
            index = self.baseline_combo.findData(current)
            if index >= 0:
                self.baseline_combo.setCurrentIndex(index)
        self.baseline_combo.blockSignals(False)

    def save_spatial_baseline(self) -> None:
        if not self.shared_state.spatial_results:
            QMessageBox.information(self, "기준본 저장", "먼저 공간분석을 실행해 결과를 만드세요.")
            return
        default_name = f"공간분석 기준본 {len(getattr(self.shared_state, 'spatial_baselines', [])) + 1}"
        name, ok = QInputDialog.getText(self, "공간분석 기준본 저장", "기준본 이름", text=default_name)
        if not ok:
            return
        snapshot = SpatialBaselineService.create_snapshot(
            name=name,
            source_layer_id=str(self.source_combo.currentData() or ""),
            analysis_mode=str(self.analysis_mode.currentData() or ANALYSIS_MODE_BOTH),
            buffer_distance_m=self._buffer_meters(),
            layers=self.shared_state.vworld_layers,
            results=self.shared_state.spatial_results,
        )
        self.shared_state.spatial_baselines.append(snapshot)
        self._baseline_combo_signature = None
        self.refresh_baselines()
        index = self.baseline_combo.findData(snapshot.baseline_id)
        if index >= 0:
            self.baseline_combo.setCurrentIndex(index)
        self.activity_log.add("공간분석 기준본 저장", f"{snapshot.name} · {snapshot.result_count}건")
        self.state_changed()
        self.status_label.setText(f"기준본 저장 완료 · {snapshot.name} · {snapshot.result_count}건")

    def compare_spatial_baseline(self) -> None:
        baseline_id = str(self.baseline_combo.currentData() or "")
        if not baseline_id:
            QMessageBox.information(self, "기준본 비교", "비교할 기준본을 선택하세요.")
            return
        snapshot = next((item for item in getattr(self.shared_state, "spatial_baselines", []) if item.baseline_id == baseline_id), None)
        if snapshot is None:
            QMessageBox.warning(self, "기준본 비교", "선택한 기준본을 찾을 수 없습니다.")
            return
        comparison = SpatialBaselineService.compare(snapshot, self.shared_state.spatial_results)
        if comparison.changed:
            message = (
                f"기준본: {snapshot.name} ({comparison.baseline_count}건)\n"
                f"현재 결과: {comparison.current_count}건\n\n"
                f"동일 {comparison.unchanged}건 · 신규 {comparison.added}건 · 제외 {comparison.removed}건"
            )
            title = "공간분석 기준본 비교 · 변경 있음"
        else:
            message = f"'{snapshot.name}'과 현재 공간분석 결과 {comparison.current_count}건이 동일합니다."
            title = "공간분석 기준본 비교 · 변경 없음"
        self.activity_log.add("공간분석 기준본 비교", f"신규 {comparison.added} · 제외 {comparison.removed}")
        QMessageBox.information(self, title, message)

    def add_selected_points(self) -> None:
        existing_result_ids = {
            point.source_layer for point in self.shared_state.points if point.source_api == "VWORLD_WFS"
        }
        numeric_ids: list[int] = []
        for point in self.shared_state.points:
            try:
                numeric_ids.append(int(point.point_id))
            except Exception:
                pass
        next_id = max(numeric_ids or [0]) + 1
        added = 0
        for row, result in enumerate(self.shared_state.spatial_results):
            check = self.result_table.cellWidget(row, 0)
            if not isinstance(check, QCheckBox) or not check.isChecked() or result.added_to_points:
                continue
            if result.result_id in existing_result_ids:
                result.added_to_points = True
                continue
            try:
                point = SpatialAnalysisService.result_to_survey_point(result, next_id)
            except Exception:
                continue
            point.source_layer = result.result_id
            self.shared_state.points.append(point)
            self.shared_state.markers.append(MapMarker.from_point(point))
            if int(point.point_id) not in self.shared_state.spatial_marker_ids:
                self.shared_state.spatial_marker_ids.append(int(point.point_id))
            result.added_to_points = True
            existing_result_ids.add(result.result_id)
            next_id += 1
            added += 1
        self._notify_state_changed()
        QMessageBox.information(self, "조사 지점 추가", f"공간분석 결과 {added}건을 조사 지점으로 추가했습니다.")

    def export_results(self) -> None:
        if not self.shared_state.spatial_results:
            QMessageBox.information(self, "결과 없음", "내보낼 공간분석 결과가 없습니다.")
            return
        default = app_base_dir() / f"Sunrise_Finder_spatial_analysis_{now_file_stamp()}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "공간분석 결과 CSV", str(default), "CSV (*.csv)")
        if not path:
            return
        ExportService.export_spatial_results(
            Path(path), self.shared_state.spatial_results, self.shared_state.spatial_analysis_profile
        )
        open_folder(Path(path))

    def _notify_state_changed(self) -> None:
        self.refresh(push_map=True)
        self.state_changed()

    def refresh(self, push_map: bool = True) -> None:
        self.refresh_sources()
        self._restore_spatial_profile()
        self.refresh_overlay_table()
        self.refresh_results()
        self.refresh_baselines()
        if push_map and self.map_ready:
            self._schedule_map_push("markers", "overlays", "photos", "vworldLayers")
        source_count = len([
            layer for layer in self.shared_state.overlays
            if layer.analysis_role not in {"buffer", "vworld_result"}
        ])
        result_count = len(self.shared_state.spatial_results)
        tone = "success" if result_count else ("warning" if source_count else "neutral")
        self.page_header.set_status(
            f"사업구간 {source_count} · 결과 {result_count} · 지도지점 {len(getattr(self.shared_state, 'spatial_marker_ids', []))}",
            tone,
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.worker is not None and self.worker.isRunning():
            self.worker.request_cancel()
            event.ignore()
            self.status_label.setText("분석 중에는 완료 또는 중지 후 종료할 수 있습니다.")
            return
        self.shutdown_map()
        super().closeEvent(event)

__all__ = ["SpatialAnalysisTab"]

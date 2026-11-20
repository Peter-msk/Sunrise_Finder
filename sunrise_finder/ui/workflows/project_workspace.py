# -*- coding: utf-8 -*-
"""Sunrise Finder UI workflow module: project_workspace.py."""
from __future__ import annotations

import tempfile
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QInputDialog
from datetime import datetime
from pathlib import Path
from sunrise_finder.constants import APP_FILE_BASENAME
from sunrise_finder.models import FieldSurveyState
from sunrise_finder.services.activity_log import ActivityLog
from sunrise_finder.services.app_settings_service import AppSettingsService
from sunrise_finder.services.project_service import PROJECT_FILE_SUFFIX, ProjectService, state_counts as _state_counts
from sunrise_finder.services.project_baseline_service import ProjectBaselineService
from sunrise_finder.services.field_survey_package_service import FieldSurveyPackageService
from sunrise_finder.services.data_quality_service import DataQualityService
from sunrise_finder.services.project_asset_service import ProjectAssetService
from sunrise_finder.services.report_service import ReportService
from sunrise_finder.ui.styles import project_page_stylesheet
from sunrise_finder.ui.layout_utils import apply_toolbar_spacing, style_button
from sunrise_finder.ui.workflow_components import WorkflowPageHeader
from sunrise_finder.ui.workflows.quality_center_dialog import QualityCenterDialog
from sunrise_finder.utils.paths import app_base_dir, now_file_stamp, open_folder
from typing import Callable

class ProjectWorkspaceTab(QWidget):
    """네 번째 탭: 프로젝트 저장/불러오기, 자동저장, 백업, 작업폴더 관리."""

    OVERVIEW_ROWS = ["프로젝트 이름", "생성 일시", "조사 지점 수", "사업구간 레이어 수", "공간분석 결과 수", "현장사진 수", "경로 계획 수", "건축HUB 조회 수", "메모"]
    OUTPUT_ITEMS = ["프로젝트 파일", "조사·경로 CSV", "공간분석 결과", "지도·경로 데이터", "건축HUB 기본정보", "보고서 패키지", "현장조사 ZIP"]

    def __init__(self, shared_state: FieldSurveyState, after_load_callback: Callable[[], None], snapshot_callback: Callable[[Path], tuple[bool, str]] | None = None, activity_log: ActivityLog | None = None, quality_navigate_callback: Callable[[str, str], None] | None = None, parent=None):
        super().__init__(parent)
        self.setProperty("uiPage", "project")
        self.setStyleSheet(project_page_stylesheet())
        self.shared_state = shared_state
        self.after_load_callback = after_load_callback
        self.snapshot_callback = snapshot_callback
        self.activity_log = activity_log or ActivityLog()
        self.quality_navigate_callback = quality_navigate_callback
        self.last_metadata: dict = {}
        self.last_output_status: dict[str, dict[str, str]] = {}
        self.current_project_path: Path | None = None
        self._refresh_signature = None
        self._quality_signature = None
        self._quality_issues = []
        self._activity_signature = None
        self._output_signature = None
        self.settings = AppSettingsService.load()
        self.last_workspace_path = Path(self.settings.last_workspace) if self.settings.last_workspace else None

        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave_now)

        self.project_name_edit = QLineEdit()
        self.project_name_edit.setPlaceholderText("예: 2026-07-현장조사_화순_소음진동")
        if self.settings.last_project_name:
            self.project_name_edit.setText(self.settings.last_project_name)
        self.memo_edit = QLineEdit()
        self.memo_edit.setPlaceholderText("프로젝트 메모 또는 현장조사 목적")
        self.recent_list = QListWidget()

        self.autosave_check = QCheckBox("자동저장 사용")
        self.autosave_check.setChecked(bool(self.settings.autosave_enabled))
        self.autosave_interval_combo = QComboBox()
        self.autosave_interval_combo.addItems(["1", "3", "5", "10", "15", "30"])
        idx = self.autosave_interval_combo.findText(str(self.settings.autosave_minutes or 5))
        self.autosave_interval_combo.setCurrentIndex(idx if idx >= 0 else 2)
        self.autosave_check.stateChanged.connect(self.configure_autosave)
        self.autosave_interval_combo.currentTextChanged.connect(self.configure_autosave)

        # --- 상단 정보 카드 4개 ---
        self.card_project_name = self._make_info_card("현재 프로젝트", "summary:project")
        self.card_save_path = self._make_info_card("저장 경로", "summary:path")
        self.card_saved_at = self._make_info_card("최근 저장 시각", "summary:saved")
        self.card_autosave = self._make_info_card("자동저장 상태", "summary:autosave")
        self.card_quality = self._make_info_card("데이터 품질", "summary:quality")
        top_cards = QHBoxLayout()
        top_cards.setSpacing(8)
        for card in (self.card_project_name, self.card_save_path, self.card_saved_at, self.card_autosave, self.card_quality):
            top_cards.addWidget(card, 1)

        self.next_action_label = QLabel("다음 권장 작업: 프로젝트 상태를 확인합니다.")
        self.next_action_label.setObjectName("nextActionLabel")
        self.next_action_label.setWordWrap(True)

        # --- 프로젝트 개요: 항목/내용 2열로 명확하게 표시 ---
        self.overview_table = QTableWidget(len(self.OVERVIEW_ROWS), 2)
        self.overview_table.setHorizontalHeaderLabels(["항목", "내용"])
        self._configure_table(self.overview_table)
        self.overview_table.verticalHeader().setVisible(False)
        self.overview_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.overview_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.overview_table.setColumnWidth(0, 132)
        self.overview_table.verticalHeader().setDefaultSectionSize(27)
        self.overview_table.setMinimumHeight(218)

        # --- 프로젝트 작업: 기능별 그룹화한 컴팩트 버튼 ---
        btn_save = QPushButton("저장")
        btn_load = QPushButton("불러오기")
        btn_autosave_settings = QPushButton("자동저장")
        btn_open_workspace = QPushButton("작업폴더")
        btn_snapshot = QPushButton("지도 스냅샷")
        btn_report_html = QPushButton("HTML 보고서")
        btn_report_package = QPushButton("보고서 패키지")
        btn_field_package = QPushButton("현장조사 ZIP")
        btn_backup_zip = QPushButton("백업")
        btn_refresh = QPushButton("새로고침")
        btn_duplicate = QPushButton("복제")
        btn_export_package = QPushButton("내보내기")
        btn_import_package = QPushButton("가져오기")
        btn_quality = QPushButton("품질검사")
        btn_relink = QPushButton("파일 재연결")
        btn_save_baseline = QPushButton("프로젝트 기준본 저장")
        btn_compare_baseline = QPushButton("기준본 비교")
        btn_save.clicked.connect(self.save_project)
        btn_load.clicked.connect(self.load_project)
        btn_autosave_settings.clicked.connect(self.open_autosave_settings)
        btn_open_workspace.clicked.connect(self.open_or_create_workspace)
        btn_snapshot.clicked.connect(self.save_map_snapshot)
        btn_report_html.clicked.connect(self.save_html_report)
        btn_report_package.clicked.connect(self.export_report_package)
        btn_field_package.clicked.connect(self.export_field_survey_package)
        btn_backup_zip.clicked.connect(self.backup_project_zip)
        btn_refresh.clicked.connect(self.refresh)
        btn_duplicate.clicked.connect(self.duplicate_project)
        btn_export_package.clicked.connect(self.export_project_package)
        btn_import_package.clicked.connect(self.import_package)
        btn_quality.clicked.connect(self.open_quality_center)
        btn_relink.clicked.connect(self.relink_project_assets)
        btn_save_baseline.clicked.connect(self.save_project_baseline)
        btn_compare_baseline.clicked.connect(self.compare_project_baseline)

        button_specs = (
            (btn_save, "primary", 82), (btn_load, "primary", 82),
            (btn_open_workspace, "project", 92), (btn_refresh, "neutral", 86),
            (btn_autosave_settings, "project", 86), (btn_backup_zip, "primary", 76),
            (btn_duplicate, "project", 76), (btn_snapshot, "project", 116),
            (btn_report_html, "project", 118), (btn_report_package, "primary", 132),
            (btn_field_package, "export", 112),
            (btn_export_package, "export", 88), (btn_import_package, "export", 88),
            (btn_quality, "lookup", 88), (btn_relink, "project", 96),
            (btn_save_baseline, "project", 132), (btn_compare_baseline, "secondary", 96),
        )
        for button, role, width in button_specs:
            style_button(button, role=role, width=width)

        def make_action_group(title: str, group_id: str, buttons: tuple[QPushButton, ...]) -> QGroupBox:
            group = QGroupBox(title)
            group.setObjectName("compactActionGroup")
            group.setProperty("uiGroup", group_id)
            grid = QGridLayout(group)
            grid.setContentsMargins(5, 7, 5, 5)
            grid.setHorizontalSpacing(5)
            grid.setVerticalSpacing(5)
            for idx, button in enumerate(buttons):
                grid.addWidget(button, idx // 2, idx % 2)
            return group

        file_group = make_action_group("파일", "file", (btn_save, btn_load, btn_open_workspace, btn_refresh, btn_relink))
        safety_group = make_action_group("보호·품질·기준선", "safety", (btn_autosave_settings, btn_backup_zip, btn_duplicate, btn_quality, btn_save_baseline, btn_compare_baseline))
        output_group = make_action_group("산출물", "output", (btn_snapshot, btn_report_html, btn_report_package, btn_field_package))
        transfer_group = make_action_group("전송", "transfer", (btn_export_package, btn_import_package))

        overview_box = QGroupBox("프로젝트 개요")
        overview_box.setObjectName("panelBox")
        overview_box.setProperty("uiCard", "overview")
        overview_layout = QVBoxLayout(overview_box)
        overview_layout.setContentsMargins(7, 9, 7, 7)
        overview_layout.setSpacing(5)
        form_row1 = QHBoxLayout()
        apply_toolbar_spacing(form_row1)
        project_label = QLabel("프로젝트명")
        project_label.setMinimumWidth(72)
        form_row1.addWidget(project_label)
        form_row1.addWidget(self.project_name_edit, 1)
        form_row2 = QHBoxLayout()
        apply_toolbar_spacing(form_row2)
        memo_label = QLabel("메모")
        memo_label.setMinimumWidth(72)
        form_row2.addWidget(memo_label)
        form_row2.addWidget(self.memo_edit, 1)
        overview_layout.addLayout(form_row1)
        overview_layout.addLayout(form_row2)
        overview_layout.addWidget(self.overview_table, 1)

        action_box = QGroupBox("프로젝트 작업")
        action_box.setObjectName("panelBox")
        action_box.setProperty("uiCard", "actions")
        action_layout = QGridLayout(action_box)
        action_layout.setContentsMargins(6, 8, 6, 6)
        action_layout.setHorizontalSpacing(6)
        action_layout.setVerticalSpacing(6)
        action_layout.addWidget(file_group, 0, 0)
        action_layout.addWidget(safety_group, 0, 1)
        action_layout.addWidget(output_group, 1, 0)
        action_layout.addWidget(transfer_group, 1, 1)
        action_layout.setColumnStretch(0, 1)
        action_layout.setColumnStretch(1, 1)

        top_split = QSplitter(Qt.Horizontal)
        top_split.addWidget(overview_box)
        top_split.addWidget(action_box)
        top_split.setSizes([720, 480])
        top_split.setStretchFactor(0, 3)
        top_split.setStretchFactor(1, 2)
        top_split.setChildrenCollapsible(False)

        # --- 최근 작업 기록: 작업내용 열을 넓게 사용 ---
        self.activity_table = QTableWidget()
        self.activity_table.setColumnCount(4)
        self.activity_table.setHorizontalHeaderLabels(["시각", "작업유형", "작업내용", "사용자"])
        self._configure_table(self.activity_table)
        self.activity_table.verticalHeader().setVisible(False)
        self.activity_table.setMinimumHeight(220)
        self.activity_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.activity_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.activity_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.activity_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        self.activity_table.setColumnWidth(0, 142)
        self.activity_table.setColumnWidth(1, 108)
        self.activity_table.setColumnWidth(3, 74)

        activity_box = QGroupBox("최근 작업 기록")
        activity_box.setObjectName("panelBox")
        activity_box.setProperty("uiCard", "activity")
        activity_layout = QVBoxLayout(activity_box)
        activity_layout.setContentsMargins(6, 8, 6, 6)
        activity_layout.addWidget(self.activity_table)

        # --- 산출물 상태: 산출물명을 첫 번째 열에 표시해 식별성 확보 ---
        self.output_table = QTableWidget(len(self.OUTPUT_ITEMS), 4)
        self.output_table.setHorizontalHeaderLabels(["산출물", "상태", "세부 정보", "최종 갱신"])
        self._configure_table(self.output_table)
        self.output_table.verticalHeader().setVisible(False)
        self.output_table.setMinimumHeight(220)
        self.output_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.output_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.output_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.output_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        self.output_table.setColumnWidth(0, 138)
        self.output_table.setColumnWidth(1, 78)
        self.output_table.setColumnWidth(3, 136)

        output_box = QGroupBox("산출물 상태")
        output_box.setObjectName("panelBox")
        output_box.setProperty("uiCard", "outputs")
        output_layout = QVBoxLayout(output_box)
        output_layout.setContentsMargins(6, 8, 6, 6)
        output_layout.addWidget(self.output_table)

        bottom_split = QSplitter(Qt.Horizontal)
        bottom_split.addWidget(activity_box)
        bottom_split.addWidget(output_box)
        bottom_split.setSizes([700, 500])
        bottom_split.setStretchFactor(0, 7)
        bottom_split.setStretchFactor(1, 5)
        bottom_split.setChildrenCollapsible(False)

        autosave_row = QHBoxLayout()
        apply_toolbar_spacing(autosave_row)
        autosave_row.addWidget(QLabel("최근 프로젝트:"))
        autosave_row.addWidget(self.recent_list, 1)
        btn_recent_load = QPushButton("선택 항목 열기")
        btn_recent_load.clicked.connect(self.load_recent_project)
        style_button(btn_recent_load, role="neutral", width=112)
        autosave_row.addWidget(btn_recent_load)
        self.recent_list.setMaximumHeight(34)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        self.page_header = WorkflowPageHeader("06", "프로젝트·산출물", "작업상태를 저장하고 백업·보고서·전달 패키지를 일관된 구조로 관리합니다.", "저장 관리")
        layout.addWidget(self.page_header)
        layout.addLayout(top_cards)
        layout.addWidget(self.next_action_label)
        layout.addWidget(top_split, 3)
        layout.addWidget(bottom_split, 4)
        layout.addLayout(autosave_row)

        self.refresh_recent_projects()
        self.configure_autosave()
        self.refresh()

    def _make_info_card(self, title: str, card_id: str) -> QGroupBox:
        card = QGroupBox()
        card.setObjectName("panelBox")
        card.setProperty("uiCard", card_id)
        card.setMinimumHeight(50)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(7, 4, 7, 4)
        card_layout.setSpacing(2)
        title_label = QLabel(title)
        title_label.setStyleSheet("color:#4B6478; font-weight:700; font-size:9pt;")
        value_label = QLabel("-")
        value_label.setObjectName("cardValue")
        value_label.setWordWrap(True)
        value_label.setStyleSheet("color:#063B66; font-weight:800; font-size:9.6pt;")
        card_layout.addWidget(title_label)
        card_layout.addWidget(value_label)
        card.value_label = value_label  # type: ignore[attr-defined]
        return card

    def _configure_table(self, table: QTableWidget) -> None:
        table.setAlternatingRowColors(True)
        table.verticalHeader().setDefaultSectionSize(28)
        table.horizontalHeader().setMinimumSectionSize(54)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.ElideRight)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)

    def _project_name(self) -> str:
        return self.project_name_edit.text().strip() or "Sunrise_Finder_Project"

    def _memo(self) -> str:
        return self.memo_edit.text().strip()

    def _save_user_settings(self) -> None:
        settings = AppSettingsService.load()
        settings.last_project_name = self._project_name()
        settings.autosave_enabled = self.autosave_check.isChecked()
        settings.autosave_minutes = int(self.autosave_interval_combo.currentText() or 5)
        if self.last_workspace_path:
            settings.last_workspace = str(self.last_workspace_path)
        AppSettingsService.save(settings)
        self.settings = settings

    def refresh_recent_projects(self) -> None:
        self.recent_list.clear()
        settings = AppSettingsService.load()
        for path in settings.recent_projects:
            label = path
            try:
                p = Path(path)
                label = f"{p.name}  —  {p.parent}"
            except (OSError, ValueError):
                label = str(path)
            self.recent_list.addItem(label)
            self.recent_list.item(self.recent_list.count() - 1).setData(32, path)
        self.settings = settings

    def configure_autosave(self) -> None:
        minutes = int(self.autosave_interval_combo.currentText() or 5)
        enabled = self.autosave_check.isChecked()
        AppSettingsService.update_autosave(enabled, minutes)
        if enabled:
            self.autosave_timer.start(minutes * 60 * 1000)
        else:
            self.autosave_timer.stop()
        self.refresh()

    def _set_card(self, card: QGroupBox, value: str) -> None:
        card.value_label.setText(value or "-")  # type: ignore[attr-defined]

    def refresh(self) -> None:
        counts = _state_counts(self.shared_state)
        autosave_state = "활성화" if self.autosave_timer.isActive() else "꺼짐"
        workspace = str(self.last_workspace_path) if self.last_workspace_path else (self.settings.last_workspace or "(없음)")
        quality_signature = DataQualityService.quick_signature(self.shared_state)
        if quality_signature != self._quality_signature:
            self._quality_issues = DataQualityService.inspect(self.shared_state)
            self._quality_signature = quality_signature
        quality = DataQualityService.summary_from_issues(self._quality_issues)
        signature = (
            tuple(sorted(counts.items())), tuple(sorted(quality.items())), self._project_name(), self._memo(), workspace, autosave_state,
            self.autosave_interval_combo.currentText(),
            str(self.last_metadata.get("updated_at") or self.last_metadata.get("created_at") or "-"),
            repr(sorted((name, tuple(sorted(info.items()))) for name, info in self.last_output_status.items())),
        )
        if signature == self._refresh_signature:
            return
        self._refresh_signature = signature

        self.setUpdatesEnabled(False)
        try:
            self._refresh_content(counts, autosave_state, workspace, quality)
        finally:
            self.setUpdatesEnabled(True)
            self.update()

    def _refresh_content(self, counts: dict, autosave_state: str, workspace: str, quality: dict) -> None:
        self._set_card(self.card_project_name, self._project_name())
        self._set_card(self.card_save_path, workspace)
        saved_at = self.last_metadata.get("updated_at") or self.last_metadata.get("created_at") or "-"
        self._set_card(self.card_saved_at, str(saved_at))
        self._set_card(self.card_autosave, f"{autosave_state} ({self.autosave_interval_combo.currentText()}분 간격)")
        self._set_card(self.card_quality, f"{quality.get('status', '정상')} · {quality.get('total', 0)}건")
        _target, next_action = DataQualityService.recommended_from_issues(self.shared_state, self._quality_issues)
        self.next_action_label.setText(f"다음 권장 작업: {next_action}")
        total_assets = counts.get("points", 0) + counts.get("photos", 0) + counts.get("routes", 0)
        tone = "success" if self.last_workspace_path else ("warning" if total_assets else "neutral")
        self.page_header.set_status("저장됨" if self.last_workspace_path else f"미저장 작업 {total_assets}", tone)

        overview_values = [
            self._project_name(),
            str(self.last_metadata.get("created_at") or "-"),
            f"{counts.get('points', 0)}개",
            f"{counts.get('overlays', 0)}개",
            f"{counts.get('spatial_results', 0)}건",
            f"{counts.get('photos', 0)}개",
            f"{counts.get('routes', 0)}개",
            f"{counts.get('building_registers', 0)}건",
            self._memo() or "-",
        ]
        for row, (name, value) in enumerate(zip(self.OVERVIEW_ROWS, overview_values)):
            self.overview_table.setItem(row, 0, self._table_item(name))
            self.overview_table.setItem(row, 1, self._table_item(value))
            self.overview_table.setRowHeight(row, 27)

        self._refresh_activity_table()
        self._refresh_output_table()

    def _table_item(self, value, editable: bool = False, center: bool = False) -> QTableWidgetItem:
        item = QTableWidgetItem(str(value))
        if center:
            item.setTextAlignment(Qt.AlignCenter)
        if not editable:
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        return item

    def _log(self, action_type: str, detail: str) -> None:
        self.activity_log.add(action_type, detail)
        self._refresh_activity_table()

    def _refresh_activity_table(self) -> None:
        entries = self.activity_log.recent(30)
        signature = tuple((e.get("시각", ""), e.get("작업유형", ""), e.get("작업내용", ""), e.get("사용자", "")) for e in entries)
        if signature == self._activity_signature:
            return
        self._activity_signature = signature
        self.activity_table.setUpdatesEnabled(False)
        try:
            self.activity_table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                self.activity_table.setItem(row, 0, self._table_item(entry["시각"]))
                self.activity_table.setItem(row, 1, self._table_item(entry["작업유형"]))
                self.activity_table.setItem(row, 2, self._table_item(entry["작업내용"]))
                self.activity_table.setItem(row, 3, self._table_item(entry["사용자"], center=True))
        finally:
            self.activity_table.setUpdatesEnabled(True)

    def _refresh_output_table(self) -> None:
        counts = _state_counts(self.shared_state)
        rows = {
            "프로젝트 파일": self.last_output_status.get("프로젝트 파일", {"상태": "미저장", "세부 정보": "-", "최종 갱신": "-"}),
            "조사·경로 CSV": {
                "상태": "생성 가능" if (self.shared_state.markers or self.shared_state.routes) else "데이터 없음",
                "세부 정보": f"지점 {counts.get('points', 0)}건, 경로 {counts.get('routes', 0)}건",
                "최종 갱신": self.last_output_status.get("조사·경로 CSV", {}).get("최종 갱신", "-"),
            },
            "공간분석 결과": {
                "상태": "있음" if counts.get("spatial_results", 0) else "없음",
                "세부 정보": f"레이어 {counts.get('vworld_layers', 0)}개, 판정 {counts.get('spatial_results', 0)}건",
                "최종 갱신": self.last_output_status.get("공간분석 결과", {}).get("최종 갱신", "-"),
            },
            "지도·경로 데이터": {
                "상태": "있음" if (counts.get("routes", 0) or counts.get("points", 0)) else "없음",
                "세부 정보": f"지점 {counts.get('points', 0)}개, 경로 {counts.get('routes', 0)}개",
                "최종 갱신": self.last_output_status.get("지도·경로 데이터", {}).get("최종 갱신", "-"),
            },
            "건축HUB 기본정보": {
                "상태": "조회됨" if counts.get("building_registers", 0) else "미조회",
                "세부 정보": f"{counts.get('building_registers', 0)}건 조회 완료",
                "최종 갱신": self.last_output_status.get("건축HUB 기본정보", {}).get("최종 갱신", "-"),
            },
            "보고서 패키지": self.last_output_status.get("보고서 패키지", {"상태": "미생성", "세부 정보": "-", "최종 갱신": "-"}),
        }
        signature = tuple((name, rows[name].get("상태", "-"), rows[name].get("세부 정보", "-"), rows[name].get("최종 갱신", "-")) for name in self.OUTPUT_ITEMS)
        if signature == self._output_signature:
            return
        self._output_signature = signature
        self.output_table.setUpdatesEnabled(False)
        try:
            for row, name in enumerate(self.OUTPUT_ITEMS):
                info = rows[name]
                self.output_table.setItem(row, 0, self._table_item(name))
                self.output_table.setItem(row, 1, self._table_item(info.get("상태", "-"), center=True))
                self.output_table.setItem(row, 2, self._table_item(info.get("세부 정보", "-")))
                self.output_table.setItem(row, 3, self._table_item(info.get("최종 갱신", "-"), center=True))
                self.output_table.setRowHeight(row, 28)
        finally:
            self.output_table.setUpdatesEnabled(True)

    def _mark_output(self, name: str, status: str, detail: str) -> None:
        self.last_output_status[name] = {"상태": status, "세부 정보": detail, "최종 갱신": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        self._refresh_output_table()

    def _remember_project(self, path: Path) -> None:
        AppSettingsService.add_recent_project(path)
        self._save_user_settings()
        self.refresh_recent_projects()

    def save_project(self) -> None:
        default = app_base_dir() / f"{APP_FILE_BASENAME}_{now_file_stamp()}{PROJECT_FILE_SUFFIX}"
        path, _ = QFileDialog.getSaveFileName(self, "Sunrise Finder 프로젝트 저장", str(default), "Sunrise Finder Project (*.sfp.json);;JSON Files (*.json)")
        if not path:
            return
        saved = ProjectService.save_project(Path(path), self.shared_state, self._project_name(), self._memo())
        self.current_project_path = saved
        self.last_metadata = {"project_name": self._project_name(), "memo": self._memo(), "updated_at": now_file_stamp()}
        self._remember_project(saved)
        self._mark_output("프로젝트 파일", "정상", saved.name)
        self._log("프로젝트 저장", f"{saved.name} 저장 완료")
        self.refresh()
        open_folder(saved)
        QMessageBox.information(self, "프로젝트 저장", f"프로젝트 파일을 저장했습니다.\n{saved}")

    def _load_project_path(self, path: Path) -> bool:
        try:
            state, metadata = ProjectService.load_project(Path(path))
        except Exception as exc:
            QMessageBox.critical(self, "프로젝트 불러오기 실패", f"프로젝트 파일을 읽을 수 없습니다.\n\n{exc}")
            return False
        self.shared_state.points = state.points
        self.shared_state.markers = state.markers
        self.shared_state.routes = state.routes
        self.shared_state.team_summaries = state.team_summaries
        self.shared_state.route_constraints = state.route_constraints
        self.shared_state.route_constraint_findings = state.route_constraint_findings
        self.shared_state.building_registers = state.building_registers
        self.shared_state.overlays = state.overlays
        self.shared_state.vworld_layers = state.vworld_layers
        self.shared_state.spatial_analysis_profile = state.spatial_analysis_profile
        self.shared_state.spatial_results = state.spatial_results
        self.shared_state.spatial_baselines = state.spatial_baselines
        self.shared_state.project_baselines = state.project_baselines
        self.shared_state.spatial_marker_ids = state.spatial_marker_ids
        self.shared_state.photos = state.photos
        self.shared_state.api_usage_log = state.api_usage_log
        self.last_metadata = metadata
        self.current_project_path = Path(path)
        if metadata.get("project_name"):
            self.project_name_edit.setText(str(metadata.get("project_name")))
        if metadata.get("memo"):
            self.memo_edit.setText(str(metadata.get("memo")))
        self._remember_project(Path(path))
        self._mark_output("프로젝트 파일", "정상", Path(path).name)
        self.after_load_callback()
        self.refresh()
        return True

    def save_project_baseline(self) -> None:
        baselines = getattr(self.shared_state, "project_baselines", [])
        default_name = f"프로젝트 기준본 {len(baselines) + 1}"
        name, ok = QInputDialog.getText(self, "프로젝트 기준본 저장", "기준본 이름", text=default_name)
        if not ok:
            return
        snapshot = ProjectBaselineService.create_snapshot(name, self.shared_state)
        baselines.append(snapshot)
        self.shared_state.project_baselines = baselines
        self._log("프로젝트 기준본 저장", f"{snapshot.name} · 7개 범주 지문 저장")
        self.next_action_label.setText("다음 권장 작업: 기준본을 프로젝트 파일에 보존하려면 저장을 실행합니다.")
        QMessageBox.information(
            self, "프로젝트 기준본 저장",
            f"'{snapshot.name}' 기준본을 저장했습니다.\n"
            "사업구간, 조사지점, 버퍼, 공간분석, 건축HUB, 사진, 팀 배정·경로의 지문을 기록했습니다.\n\n"
            "기준본은 현재 프로젝트 메모리에 추가되었습니다. 계속 보존하려면 프로젝트 파일을 저장하세요.",
        )

    def compare_project_baseline(self) -> None:
        baselines = list(getattr(self.shared_state, "project_baselines", []))
        if not baselines:
            QMessageBox.information(self, "프로젝트 기준본 비교", "저장된 프로젝트 기준본이 없습니다.")
            return
        labels = [f"{row.name} · {row.created_at} · {row.baseline_id}" for row in baselines]
        label, ok = QInputDialog.getItem(self, "프로젝트 기준본 비교", "비교 기준본", labels, len(labels) - 1, False)
        if not ok:
            return
        snapshot = baselines[labels.index(label)]
        comparison = ProjectBaselineService.compare(snapshot, self.shared_state)
        changed = [row for row in comparison.category_deltas if row.changed]
        if not changed:
            detail = "모든 비교 범주가 기준본과 동일합니다."
            title = "프로젝트 기준본 비교 · 변경 없음"
        else:
            detail = "\n".join(
                f"{row.label}: 신규 {row.added} · 제외 {row.removed} · 수정 {row.modified}"
                for row in changed
            )
            title = "프로젝트 기준본 비교 · 변경 있음"
        self._log("프로젝트 기준본 비교", f"{snapshot.name} · 변경 범주 {len(changed)}개")
        QMessageBox.information(
            self, title,
            f"기준본: {snapshot.name}\n기준 시각: {snapshot.created_at}\n\n{detail}\n\n"
            "비교 결과는 변경 검토용입니다. 법적·환경영향평가 적합 판정으로 사용하지 마세요.",
        )

    def load_project(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Sunrise Finder 프로젝트 불러오기", str(app_base_dir()), "Sunrise Finder Project (*.sfp.json *.json)")
        if not path:
            return
        if self._load_project_path(Path(path)):
            self._log("프로젝트 불러오기", f"{Path(path).name} 불러옴")
            QMessageBox.information(self, "프로젝트 불러오기", ProjectService.summary_text(self.shared_state, self.last_metadata))

    def load_recent_project(self) -> None:
        item = self.recent_list.currentItem()
        if item is None:
            QMessageBox.warning(self, "최근 프로젝트 선택 없음", "최근 프로젝트 목록에서 항목을 선택하세요.")
            return
        path = Path(str(item.data(32)))
        if not path.exists():
            QMessageBox.warning(self, "최근 프로젝트 없음", f"파일이 존재하지 않습니다.\n{path}")
            return
        if self._load_project_path(path):
            self._log("프로젝트 불러오기", f"{path.name} 불러옴(최근 목록)")
            QMessageBox.information(self, "최근 프로젝트 열기", f"프로젝트를 불러왔습니다.\n{path}")

    def offer_recovery_candidates(self) -> None:
        """Offer the newest valid previous/autosave after an unclean application exit."""
        settings = AppSettingsService.load()
        if not settings.recent_projects:
            return
        primary = Path(settings.recent_projects[0])
        roots = []
        if settings.last_workspace:
            roots.append(Path(settings.last_workspace))
        roots.extend([primary.parent, app_base_dir()])
        rows = []
        seen = set()
        for root in roots:
            for row in ProjectService.recovery_candidates(primary, root, settings.last_project_name or primary.stem):
                key = str(row["path"])
                if key not in seen:
                    rows.append(row)
                    seen.add(key)
        rows.sort(key=lambda row: int(row["modified_ns"]), reverse=True)
        candidate = next((row for row in rows if row.get("newer_than_primary")), rows[0] if not primary.exists() and rows else None)
        if not candidate:
            return
        path = Path(candidate["path"])
        kind = "자동저장본" if candidate.get("kind") == "autosave" else "이전 정상본"
        reply = QMessageBox.question(
            self, "비정상 종료 복구",
            f"이전 실행이 정상 종료되지 않은 것으로 확인되었습니다.\n\n{kind}: {path.name}\n"
            "이 복구 후보를 열겠습니까? 현재 프로젝트 원본은 변경하지 않습니다.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if reply == QMessageBox.Yes and self._load_project_path(path):
            self._log("비정상 종료 복구", f"{kind} {path.name} 로 복구")

    def open_quality_center(self) -> None:
        dialog = QualityCenterDialog(self.shared_state, self.quality_navigate_callback, self)
        dialog.exec()
        issues = DataQualityService.inspect(self.shared_state)
        self._quality_signature = DataQualityService.quick_signature(self.shared_state)
        self._quality_issues = issues
        self._log("품질검사", f"프로젝트 품질 항목 {len(issues)}건 확인")
        self.refresh()

    def relink_project_assets(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "프로젝트 원본 파일을 찾을 폴더 선택", str(self.last_workspace_path or app_base_dir()))
        if not folder:
            return
        result = ProjectAssetService.relink_missing(self.shared_state, Path(folder))
        self._log("파일 재연결", f"사진 {result.photos_relinked}건 / 오버레이 {result.overlays_relinked}건 / 미해결 {result.unresolved}건")
        self.after_load_callback()
        self.refresh()
        QMessageBox.information(
            self, "파일 재연결",
            f"검색 파일 {result.scanned_files}개\n사진 재연결 {result.photos_relinked}건\n오버레이 재연결 {result.overlays_relinked}건\n미해결 {result.unresolved}건",
        )

    def open_autosave_settings(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("자동저장 설정")
        layout = QVBoxLayout(dialog)
        check = QCheckBox("자동저장 사용")
        check.setChecked(self.autosave_check.isChecked())
        row = QHBoxLayout()
        row.addWidget(QLabel("저장 간격(분):"))
        combo = QComboBox()
        combo.addItems(["1", "3", "5", "10", "15", "30"])
        combo.setCurrentText(self.autosave_interval_combo.currentText())
        row.addWidget(combo)
        layout.addWidget(check)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.autosave_check.setChecked(check.isChecked())
            self.autosave_interval_combo.setCurrentText(combo.currentText())
            self.configure_autosave()
            self._log("자동저장 설정", f"{'사용' if check.isChecked() else '해제'} / {combo.currentText()}분 간격")

    def open_or_create_workspace(self) -> None:
        path = self.last_workspace_path or (Path(self.settings.last_workspace) if self.settings.last_workspace else None)
        if path and Path(path).exists():
            open_folder(Path(path))
            return
        reply = QMessageBox.question(
            self, "작업폴더 없음",
            "아직 작업폴더가 없습니다. 새 표준 작업폴더를 생성하시겠습니까?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return
        folder = QFileDialog.getExistingDirectory(self, "작업폴더를 생성할 상위 폴더 선택", str(app_base_dir()))
        if not folder:
            return
        folders = ProjectService.create_workspace(Path(folder), self._project_name())
        self.last_workspace_path = folders["workspace"]
        AppSettingsService.set_last_workspace(self.last_workspace_path)
        self._save_user_settings()
        self._log("작업폴더 생성", str(folders["workspace"]))
        self.refresh()
        open_folder(folders["workspace"])

    def export_project_package(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "내보낼 프로젝트 패키지 상위 폴더 선택", str(app_base_dir()))
        if not folder:
            return
        outputs = ProjectService.export_project_package(Path(folder), self.shared_state, self._project_name(), self._memo())
        self.last_workspace_path = outputs["workspace"]
        AppSettingsService.set_last_workspace(self.last_workspace_path)
        self._remember_project(outputs["project_file"])
        self.last_metadata = {"project_name": self._project_name(), "memo": self._memo(), "updated_at": now_file_stamp()}
        self._mark_output("CSV 파일(마커/경로)", "생성됨", f"{len(outputs) - 1}개 파일")
        self._mark_output("경로 데이터", "생성됨", f"{len(self.shared_state.routes)}개 경로")
        self._log("내보내기", f"프로젝트 패키지 {outputs['workspace'].name}")
        self.refresh()
        open_folder(outputs["workspace"])
        QMessageBox.information(self, "내보내기 완료", f"프로젝트 패키지를 저장했습니다.\n{outputs['workspace']}\n\n포함 파일: {len(outputs) - 1}개")

    def export_field_survey_package(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "현장조사 ZIP을 저장할 상위 폴더 선택", str(app_base_dir()))
        if not folder:
            return
        try:
            with tempfile.TemporaryDirectory(prefix="sunrise_field_map_", dir=folder) as temp_map_dir:
                map_snapshot = self._make_temporary_snapshot(Path(temp_map_dir))
                outputs = FieldSurveyPackageService.export(
                    Path(folder), self.shared_state, self._project_name(), self._memo(), map_snapshot
                )
        except Exception as exc:
            QMessageBox.critical(self, "현장조사 ZIP 생성 실패", str(exc))
            return
        self.last_workspace_path = outputs["workspace"]
        AppSettingsService.set_last_workspace(self.last_workspace_path)
        self._save_user_settings()
        self._mark_output("현장조사 ZIP", "생성됨", outputs["field_zip"].name)
        self._log("현장조사 패키지", outputs["field_zip"].name)
        self.refresh()
        open_folder(outputs["field_zip"])
        QMessageBox.information(
            self, "현장조사 ZIP 생성 완료",
            f"현장조사 전달 ZIP을 생성했습니다.\n{outputs['field_zip']}\n\n"
            f"팀별 방문순서: {outputs['team_visit_order'].name}\n"
            f"사진 촬영 체크리스트: {outputs['photo_checklist'].name}\n"
            f"모바일 오프라인 안내: {outputs['mobile_guide'].name}\n"
            f"사진 증거목록: {outputs['photo_evidence'].name}\n"
            f"지도 스냅샷: {'포함' if outputs.get('map_snapshot') else '미포함 (manifest에 사유 기록)'}"
        )

    def import_package(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "가져올 백업 ZIP 또는 프로젝트 파일 선택", str(app_base_dir()),
            "백업/프로젝트 (*.zip *.sfp.json *.json)",
        )
        if not path_str:
            return
        source = Path(path_str)
        target = source
        if source.suffix.lower() == ".zip":
            try:
                tmp_dir = Path(tempfile.mkdtemp(prefix="sfp_import_"))
                candidates = ProjectService.extract_project_archive(source, tmp_dir)
                if not candidates:
                    QMessageBox.warning(self, "가져오기 실패", "ZIP 안에서 프로젝트 파일(.sfp.json)을 찾지 못했습니다.")
                    return
                target = candidates[0]
            except Exception as exc:
                QMessageBox.critical(self, "가져오기 실패", str(exc))
                return
        if self._load_project_path(target):
            self._log("가져오기", f"{source.name} 에서 프로젝트를 가져옴")
            QMessageBox.information(self, "가져오기 완료", f"'{source.name}'에서 프로젝트를 가져왔습니다.")

    def duplicate_project(self) -> None:
        base_name = f"{self._project_name()}_복제"
        default = app_base_dir() / f"{APP_FILE_BASENAME}_{base_name}_{now_file_stamp()}{PROJECT_FILE_SUFFIX}"
        path, _ = QFileDialog.getSaveFileName(self, "프로젝트 복제본 저장", str(default), "Sunrise Finder Project (*.sfp.json)")
        if not path:
            return
        saved = ProjectService.save_project(Path(path), self.shared_state, base_name, self._memo())
        self._remember_project(saved)
        self._log("프로젝트 복제", f"현재 상태를 {saved.name} 로 복제 저장")
        self.refresh()
        open_folder(saved)
        QMessageBox.information(self, "프로젝트 복제", f"현재 작업 상태를 복제본으로 저장했습니다.\n{saved}")

    def backup_project_zip(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "백업을 생성할 상위 폴더 선택", str(app_base_dir()))
        if not folder:
            return
        zip_path = ProjectService.backup_project_zip(Path(folder), self.shared_state, self._project_name(), self._memo())
        self._log("백업 생성", zip_path.name)
        open_folder(zip_path)
        QMessageBox.information(self, "백업 생성", f"프로젝트 백업 ZIP을 생성했습니다.\n{zip_path}")

    def autosave_now(self) -> None:
        try:
            autosave_root = self.last_workspace_path or (self.current_project_path.parent if self.current_project_path else app_base_dir())
            path = ProjectService.autosave_project(autosave_root, self.shared_state, self._project_name(), self._memo())
            self.last_metadata = {"project_name": self._project_name(), "memo": self._memo(), "updated_at": now_file_stamp()}
            self._save_user_settings()
            self._mark_output("프로젝트 파일", "정상", f"{path.name} (자동저장)")
            self._log("자동저장", path.name)
            self.refresh()
        except Exception as exc:
            QMessageBox.warning(self, "자동저장 실패", str(exc))

    def save_map_snapshot(self) -> None:
        if not self.snapshot_callback:
            QMessageBox.warning(self, "스냅샷 저장 불가", "지도 탭 스냅샷 콜백이 연결되지 않았습니다.")
            return
        default = app_base_dir() / f"{APP_FILE_BASENAME}_지도스냅샷_{now_file_stamp()}.png"
        path, _ = QFileDialog.getSaveFileName(self, "지도 스냅샷 저장", str(default), "PNG Image (*.png)")
        if not path:
            return
        ok, msg = self.snapshot_callback(Path(path))
        if ok:
            self._log("스냅샷 저장", Path(path).name)
            open_folder(Path(path))
            QMessageBox.information(self, "스냅샷 저장", f"지도 스냅샷을 저장했습니다.\n{msg}")
        else:
            QMessageBox.warning(self, "스냅샷 저장 실패", msg)

    def _make_temporary_snapshot(self, folder: Path) -> Path | None:
        """보고서 패키지에 포함할 overview 지도 스냅샷을 임시 저장한다."""
        if not self.snapshot_callback:
            return None
        try:
            folder = Path(folder)
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{APP_FILE_BASENAME}_overview_map_{now_file_stamp()}.png"
            ok, _msg = self.snapshot_callback(path)
            return path if ok and path.exists() else None
        except Exception:
            return None

    def save_html_report(self) -> None:
        default = app_base_dir() / f"{APP_FILE_BASENAME}_현장조사_요약보고서_{now_file_stamp()}.html"
        path, _ = QFileDialog.getSaveFileName(self, "보고서 생성", str(default), "HTML Files (*.html)")
        if not path:
            return
        snapshot = self._make_temporary_snapshot(Path(path).parent)
        ReportService.write_html_report(Path(path), self.shared_state, self._project_name(), self._memo(), snapshot)
        self._log("보고서 생성", Path(path).name)
        open_folder(Path(path))
        QMessageBox.information(self, "보고서 생성 완료", f"요약보고서를 저장했습니다.\n{path}")

    def export_report_package(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "보고서 패키지를 저장할 상위 폴더 선택", str(app_base_dir()))
        if not folder:
            return
        temp_snapshot = self._make_temporary_snapshot(Path(folder) / "_temp_maps")
        outputs = ReportService.export_report_package(Path(folder), self.shared_state, self._project_name(), self._memo(), temp_snapshot)
        self.last_workspace_path = outputs["package"]
        AppSettingsService.set_last_workspace(self.last_workspace_path)
        self._save_user_settings()
        self._mark_output("보고서 패키지", "생성됨", f"{len(outputs) - 1}개 파일 포함")
        self._log("보고서 패키지", outputs["package"].name)
        self.refresh()
        open_folder(outputs["package"])
        QMessageBox.information(self, "보고서 패키지 저장", f"보고서 패키지를 저장했습니다.\n{outputs['package']}\n\n포함 파일: {len(outputs) - 1}개")

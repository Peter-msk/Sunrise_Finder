# -*- coding: utf-8 -*-
"""사용자 중심의 설정·업데이트·도움말 화면."""
from __future__ import annotations

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QMessageBox,
    QPushButton, QSpinBox, QSplitter, QTextBrowser, QVBoxLayout, QWidget,
)

from sunrise_finder.constants import APP_VERSION
from sunrise_finder.services.app_settings_service import AppSettingsService
from sunrise_finder.ui.layout_utils import apply_toolbar_spacing, style_mixed_button_group
from sunrise_finder.ui.user_guide import UserGuideDialog
from sunrise_finder.ui.styles import settings_page_stylesheet
from sunrise_finder.ui.workflow_components import WorkflowPageHeader, WorkflowNotice
from sunrise_finder.ui.workflows.advanced_tools_dialog import AdvancedToolsDialog
from sunrise_finder.ui.workflows.update_notice_panel import UpdateNoticePanel


class SettingsTab(QWidget):
    """일반 사용자가 필요한 설정과 안내만 기본 화면에 표시한다."""

    settings_applied = Signal(object)

    def __init__(self, get_key_status_callback, reload_keys_callback=None, get_api_keys_callback=None, parent=None):
        super().__init__(parent)
        self.setProperty("uiPage", "settings")
        self.setStyleSheet(settings_page_stylesheet())
        self.get_key_status_callback = get_key_status_callback
        self.reload_keys_callback = reload_keys_callback
        self.get_api_keys_callback = get_api_keys_callback
        self._advanced_dialog: AdvancedToolsDialog | None = None

        self.startup_tab_combo = QComboBox()
        self.startup_tab_combo.addItems([
            "1. 주소·좌표 변환", "2. 지도·경로", "3. 공간분석", "4. 현장사진",
            "5. 건축HUB 자료조회", "6. 프로젝트 관리", "7. 설정·도움말",
        ])
        self.show_guide_check = QCheckBox("새 버전 첫 실행 때 사용설명서 표시")
        self.confirm_exit_check = QCheckBox("작업 자료가 있으면 종료 전에 확인")
        self.lazy_map_check = QCheckBox("지도 탭을 열 때 지도를 불러와 시작 속도 개선")
        self.compact_ui_check = QCheckBox("화면을 간결하게 표시")
        self.auto_update_check = QCheckBox("프로그램 시작 시 새 버전과 공지 확인")
        self.autosave_check = QCheckBox("프로젝트 자동저장")
        self.autosave_minutes = QSpinBox()
        self.autosave_minutes.setRange(1, 120)
        self.autosave_minutes.setSuffix(" 분마다")
        self.api_budget_combo = QComboBox()
        self.api_budget_combo.addItem("단일 PC 안전예산 85%", "balanced")
        self.api_budget_combo.addItem("여러 PC 공유 키 안전예산 70%", "saving")
        self.api_budget_combo.addItem("공급자 한도 100%", "full")
        self.api_budget_combo.setToolTip("같은 API 키를 여러 PC에서 쓰면 70%를 선택해 공급자 한도를 공동으로 보호합니다.")

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(9)
        form.addRow("시작 화면", self.startup_tab_combo)
        form.addRow("사용 안내", self.show_guide_check)
        form.addRow("종료 확인", self.confirm_exit_check)
        form.addRow("지도 불러오기", self.lazy_map_check)
        form.addRow("화면 구성", self.compact_ui_check)
        form.addRow("업데이트 확인", self.auto_update_check)
        autosave_row = QHBoxLayout()
        autosave_row.addWidget(self.autosave_check)
        autosave_row.addWidget(self.autosave_minutes)
        autosave_row.addStretch(1)
        form.addRow("자동저장", autosave_row)
        form.addRow("API 안전예산", self.api_budget_combo)

        btn_save = QPushButton("설정 저장")
        btn_guide = QPushButton("전체 사용설명서")
        btn_reset_guide = QPushButton("첫 실행 안내 다시 보기")
        style_mixed_button_group(
            ((btn_save, "primary"), (btn_guide, "project"), (btn_reset_guide, "neutral")),
            width=180,
        )
        btn_save.clicked.connect(self.save_settings)
        btn_guide.clicked.connect(self.open_user_guide)
        btn_reset_guide.clicked.connect(self.reset_guide_state)
        basic_buttons = QHBoxLayout()
        apply_toolbar_spacing(basic_buttons)
        basic_buttons.addWidget(btn_save)
        basic_buttons.addWidget(btn_guide)
        basic_buttons.addWidget(btn_reset_guide)
        basic_buttons.addStretch(1)

        basic_box = QGroupBox("기본 설정")
        basic_box.setObjectName("panelBox")
        basic_box.setProperty("uiCard", "basicSettings")
        basic_layout = QVBoxLayout(basic_box)
        basic_layout.addLayout(form)
        basic_layout.addLayout(basic_buttons)

        self.key_status_browser = QTextBrowser()
        self.key_status_browser.setOpenExternalLinks(False)
        self.key_status_browser.setMinimumHeight(150)
        btn_reload = QPushButton("연결정보 다시 읽기")
        btn_check = QPushButton("서비스 연결 확인")
        btn_trouble = QPushButton("문제 해결 도구")
        style_mixed_button_group(
            ((btn_reload, "neutral"), (btn_check, "primary"), (btn_trouble, "neutral")),
            width=160,
        )
        btn_reload.clicked.connect(self.reload_keys)
        btn_check.clicked.connect(self.open_connection_check)
        btn_trouble.clicked.connect(self.open_advanced_tools)
        service_buttons = QHBoxLayout()
        apply_toolbar_spacing(service_buttons)
        service_buttons.addWidget(btn_reload)
        service_buttons.addWidget(btn_check)
        service_buttons.addWidget(btn_trouble)
        service_buttons.addStretch(1)

        service_box = QGroupBox("외부 서비스 연결")
        service_box.setObjectName("panelBox")
        service_box.setProperty("uiCard", "serviceConnections")
        service_layout = QVBoxLayout(service_box)
        service_layout.addWidget(WorkflowNotice(
            "지도·주소·건축자료·경로 기능에 필요한 연결정보의 등록 여부만 표시합니다. 키 내용은 화면에 표시하지 않습니다.",
            "info",
        ))
        service_layout.addWidget(self.key_status_browser, 1)
        service_layout.addLayout(service_buttons)

        self.quick_guide = QTextBrowser()
        self.quick_guide.setOpenExternalLinks(False)
        self.quick_guide.setHtml(f"""
<h3>Sunrise Finder v{APP_VERSION} 빠른 작업 순서</h3>
<ol>
<li>주소·좌표를 검색하고 <b>통합 지점으로 반영</b>합니다.</li>
<li>지도·경로에서 조사팀과 지점 역할을 정하고 경로를 계산합니다.</li>
<li>공간분석에서 사업구간과 주변 보호·용도지역을 검토합니다.</li>
<li>현장사진과 건축자료를 지점에 연결합니다.</li>
<li>프로젝트 관리에서 저장·백업·결과물을 생성합니다.</li>
</ol>
<p>업데이트는 사용자가 진행을 승인한 경우에만 내려받고 적용합니다.</p>
""")
        guide_box = QGroupBox("빠른 사용안내")
        guide_box.setObjectName("panelBox")
        guide_box.setProperty("uiCard", "quickGuide")
        guide_layout = QVBoxLayout(guide_box)
        guide_layout.addWidget(self.quick_guide)

        left_split = QSplitter(Qt.Vertical)
        left_split.addWidget(basic_box)
        left_split.addWidget(service_box)
        left_split.setSizes([410, 310])
        left_split.setChildrenCollapsible(False)

        self.update_notice_panel = UpdateNoticePanel(parent=self)
        self.update_notice_panel.setProperty("uiCard", "updateNotice")

        right_split = QSplitter(Qt.Vertical)
        right_split.addWidget(self.update_notice_panel)
        right_split.addWidget(guide_box)
        right_split.setSizes([470, 250])
        right_split.setChildrenCollapsible(False)

        body = QSplitter(Qt.Horizontal)
        body.addWidget(left_split)
        body.addWidget(right_split)
        body.setSizes([600, 760])
        body.setStretchFactor(0, 1)
        body.setStretchFactor(1, 1)
        body.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.page_header = WorkflowPageHeader(
            "07", "설정·도움말", "기본 동작, 업데이트, 공지사항과 사용안내를 관리합니다.", "사용 준비",
        )
        layout.addWidget(self.page_header)
        layout.addWidget(body, 1)
        self.refresh()

    @property
    def api_worker(self):
        return self._advanced_dialog.api_worker if self._advanced_dialog is not None else None

    @property
    def update_worker(self):
        return self.update_notice_panel.worker

    def refresh(self) -> None:
        settings = AppSettingsService.load()
        self.startup_tab_combo.setCurrentIndex(max(0, min(6, settings.startup_tab_index)))
        self.show_guide_check.setChecked(settings.show_startup_guide)
        self.confirm_exit_check.setChecked(settings.confirm_exit)
        self.lazy_map_check.setChecked(settings.lazy_map_loading)
        self.compact_ui_check.setChecked(settings.compact_ui)
        self.auto_update_check.setChecked(settings.auto_check_updates)
        self.autosave_check.setChecked(settings.autosave_enabled)
        self.autosave_minutes.setValue(settings.autosave_minutes)
        budget_index = self.api_budget_combo.findData(settings.api_quota_profile)
        self.api_budget_combo.setCurrentIndex(max(0, budget_index))
        try:
            self.key_status_browser.setHtml(self.get_key_status_callback())
        except Exception:
            self.key_status_browser.setHtml("<p>서비스 연결 정보를 읽지 못했습니다.</p>")

    def save_settings(self) -> None:
        settings = AppSettingsService.load()
        settings.startup_tab_index = self.startup_tab_combo.currentIndex()
        settings.show_startup_guide = self.show_guide_check.isChecked()
        settings.confirm_exit = self.confirm_exit_check.isChecked()
        settings.lazy_map_loading = self.lazy_map_check.isChecked()
        settings.compact_ui = self.compact_ui_check.isChecked()
        settings.auto_check_updates = self.auto_update_check.isChecked()
        settings.autosave_enabled = self.autosave_check.isChecked()
        settings.autosave_minutes = self.autosave_minutes.value()
        settings.api_quota_profile = str(self.api_budget_combo.currentData() or "balanced")
        AppSettingsService.save(settings)
        self.settings_applied.emit(settings)
        self.page_header.set_status("설정 저장됨", "success")
        QMessageBox.information(self, "설정 저장", "설정을 저장하고 현재 창에 적용했습니다.")

    def open_user_guide(self) -> None:
        UserGuideDialog(self, first_run=False).exec()

    def reset_guide_state(self) -> None:
        settings = AppSettingsService.load()
        settings.guide_seen_version = ""
        settings.show_startup_guide = True
        AppSettingsService.save(settings)
        self.show_guide_check.setChecked(True)
        QMessageBox.information(self, "사용설명서", "다음 실행 때 첫 실행 안내가 다시 표시됩니다.")

    def reload_keys(self) -> None:
        if self.reload_keys_callback:
            self.reload_keys_callback()
        self.refresh()

    def open_connection_check(self) -> None:
        dialog = self._get_advanced_dialog()
        dialog.run_api_communication_check()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def open_advanced_tools(self) -> None:
        self._get_advanced_dialog().exec()

    def _get_advanced_dialog(self) -> AdvancedToolsDialog:
        if self._advanced_dialog is None:
            self._advanced_dialog = AdvancedToolsDialog(
                self.get_key_status_callback,
                self.reload_keys_callback,
                self.get_api_keys_callback,
                self,
            )
        return self._advanced_dialog

    def startup_update_notice_check(self) -> None:
        self.update_notice_panel.startup_check()

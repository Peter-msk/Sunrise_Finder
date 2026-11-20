# -*- coding: utf-8 -*-
"""Sunrise Finder UI workflow module: address_coordinate_hub.py."""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget
from sunrise_finder.models import FieldSurveyState
from sunrise_finder.services.activity_log import ActivityLog
from sunrise_finder.services.state_integration_service import StateIntegrationService
from sunrise_finder.ui.styles import address_page_stylesheet
from sunrise_finder.ui.layout_utils import apply_toolbar_spacing, style_button
from sunrise_finder.ui.tabs import BatchTab, CoordinateTab, SingleTab
from sunrise_finder.ui.workflow_components import WorkflowPageHeader, WorkflowNotice
from typing import Callable

class AddressCoordinateHubTab(QWidget):
    """첫 번째 탭: 주소/좌표 변환 통합 허브."""

    def __init__(self, get_keys_callback, shared_state: FieldSurveyState, after_sync_callback: Callable[[], None], activity_log: ActivityLog | None = None, parent=None):
        super().__init__(parent)
        self.setProperty("uiPage", "address")
        self.setStyleSheet(address_page_stylesheet())
        self.shared_state = shared_state
        self.after_sync_callback = after_sync_callback
        self.activity_log = activity_log or ActivityLog()
        self.inner = QTabWidget()
        self.inner.setObjectName("workflowModeTabs")
        self.single_tab = SingleTab(get_keys_callback)
        self.batch_tab = BatchTab(get_keys_callback)
        self.coordinate_tab = CoordinateTab(get_keys_callback)
        self.inner.addTab(self.single_tab, "단건 주소·좌표")
        self.inner.addTab(self.batch_tab, "CSV/엑셀 일괄")
        self.inner.addTab(self.coordinate_tab, "좌표 목록 판독")

        guide = QLabel("변환 결과를 지도·경로·건축HUB 자료조회 탭에서 재사용할 수 있습니다.")
        guide.setProperty("uiRole", "emptyHint")
        btn_sync = QPushButton("현재 변환 결과를 통합 지점으로 반영")
        style_button(btn_sync, role="primary", width=270)
        btn_sync.clicked.connect(self.sync_to_shared_state)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.page_header = WorkflowPageHeader("01", "주소·좌표 변환", "주소·장소·좌표를 표준화하고 다음 업무 단계에서 재사용할 통합 지점을 만듭니다.", "입력 단계")
        layout.addWidget(self.page_header)
        layout.addWidget(WorkflowNotice("검색 결과를 검토한 뒤 ‘통합 지점으로 반영’을 실행해야 지도·건축HUB 자료조회·현장사진 탭에 전달됩니다."))
        top = QHBoxLayout()
        apply_toolbar_spacing(top)
        top.addWidget(guide)
        top.addStretch(1)
        top.addWidget(btn_sync)
        layout.addLayout(top)
        layout.addWidget(self.inner)

    def _current_batch_state(self):
        widget = self.inner.currentWidget()
        return getattr(widget, "state", None)

    def sync_to_shared_state(self) -> None:
        state = self._current_batch_state()
        if not state or not getattr(state, "results", None):
            QMessageBox.warning(self, "반영할 결과 없음", "먼저 주소 또는 좌표 변환을 수행하세요.")
            return
        report = StateIntegrationService.merge_search_results(self.shared_state, state.results)
        self.activity_log.add("포인트 안전 병합", report.summary())
        self.after_sync_callback()
        message = "주소·좌표 결과를 통합 프로젝트에 안전하게 병합했습니다.\n\n" + report.summary()
        if report.routes_cleared:
            message += "\n\nWGS84 좌표가 변경된 지점이 있어 기존 경로 분석 결과를 초기화했습니다. 다시 경로분석을 실행하세요."
        QMessageBox.information(self, "통합 지점 반영", message)

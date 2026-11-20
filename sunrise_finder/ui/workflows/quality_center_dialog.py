# -*- coding: utf-8 -*-
"""Project data-quality center dialog."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout

from ...models import FieldSurveyState
from ...services.data_quality_service import DataQualityService, QualityIssue
from ..layout_utils import style_button


class QualityCenterDialog(QDialog):
    def __init__(self, state: FieldSurveyState, navigate_callback: Callable[[str, str], None] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.state = state
        self.navigate_callback = navigate_callback
        self.issues: list[QualityIssue] = []
        self.setWindowTitle("프로젝트 데이터 품질검사")
        self.resize(980, 600)
        self.setProperty("uiPage", "qualityCenter")

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["등급", "분류", "대상", "ID", "검사내용", "권장조치"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        for col, width in ((0, 86), (1, 100), (2, 92), (3, 110)):
            self.table.setColumnWidth(col, width)
        self.table.doubleClicked.connect(self.navigate_selected)

        btn_refresh = QPushButton("다시 검사")
        btn_go = QPushButton("선택 항목으로 이동")
        btn_close = QPushButton("닫기")
        style_button(btn_refresh, role="neutral", width=96)
        style_button(btn_go, role="primary", width=138)
        style_button(btn_close, role="neutral", width=84)
        btn_refresh.clicked.connect(self.refresh)
        btn_go.clicked.connect(self.navigate_selected)
        btn_close.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(btn_refresh)
        buttons.addStretch(1)
        buttons.addWidget(btn_go)
        buttons.addWidget(btn_close)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        layout.addWidget(self.summary)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)
        self.refresh()

    @staticmethod
    def _item(text: object, center: bool = False) -> QTableWidgetItem:
        item = QTableWidgetItem(str(text))
        if center:
            item.setTextAlignment(Qt.AlignCenter)
        return item

    def refresh(self) -> None:
        self.issues = DataQualityService.inspect(self.state)
        summary = DataQualityService.summary_from_issues(self.issues)
        target, action = DataQualityService.recommended_from_issues(self.state, self.issues)
        self.summary.setText(
            f"오류 {summary['errors']} · 주의 {summary['warnings']} · 확인 권장 {summary['reviews']} · 총 {summary['total']}건\n"
            f"다음 권장 작업: {action}"
        )
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self.issues))
            for row, issue in enumerate(self.issues):
                values = (issue.severity, issue.category, issue.target, issue.item_id, issue.message, issue.action)
                for col, value in enumerate(values):
                    self.table.setItem(row, col, self._item(value, center=col < 4))
                self.table.setRowHeight(row, 28)
        finally:
            self.table.setUpdatesEnabled(True)

    def navigate_selected(self, *_args) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self.issues) or self.navigate_callback is None:
            return
        issue = self.issues[row]
        self.navigate_callback(issue.target, issue.item_id)

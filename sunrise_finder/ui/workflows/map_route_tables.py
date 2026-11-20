# -*- coding: utf-8 -*-
"""지도·경로 표의 열 계약과 공통 표시 정책.

메인 화면은 사용자가 선택한 한 팀만 보여 주고, 지점 목록과 경로 목록을 위·아래로 배치해 각 표의 열을 충분히 표시한다. 전체 팀 비교는 별도 팝업에서 제공한다.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

POINT_LIST_UI_COLUMNS = ["구분", "지점명", "주소", "메모"]
ROUTE_PLAN_UI_COLUMNS = ["구분", "경로(시점, 경유, 종점)", "거리(km)", "시간(분)", "통행료(원)"]
TEAM_COMPARISON_UI_COLUMNS = ["구분", "지점개수", "이동거리(km)", "소요시간(분)", "비용(원)"]


def configure_table(table: QTableWidget) -> None:
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(27)
    table.horizontalHeader().setMinimumSectionSize(38)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setEditTriggers(
        QAbstractItemView.DoubleClicked
        | QAbstractItemView.SelectedClicked
        | QAbstractItemView.EditKeyPressed
    )
    table.setWordWrap(False)
    table.setTextElideMode(Qt.ElideRight)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    table.horizontalHeader().setStretchLastSection(False)


def table_item(value, *, editable: bool = False, center: bool = False) -> QTableWidgetItem:
    text_value = str(value)
    item = QTableWidgetItem(text_value)
    if text_value:
        item.setToolTip(text_value)
    if center:
        item.setTextAlignment(Qt.AlignCenter)
    if not editable:
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    return item


def set_table_item(
    table: QTableWidget, row: int, col: int, value, *, editable: bool = False, center: bool = False
) -> None:
    table.setItem(row, col, table_item(value, editable=editable, center=center))


def apply_column_policy(table: QTableWidget, widths: list[int], *, stretch_column: int) -> None:
    header = table.horizontalHeader()
    for idx in range(table.columnCount()):
        header.setSectionResizeMode(idx, QHeaderView.Fixed)
    for idx, width in enumerate(widths):
        if idx < table.columnCount():
            table.setColumnWidth(idx, width)
    if 0 <= stretch_column < table.columnCount():
        header.setSectionResizeMode(stretch_column, QHeaderView.Stretch)


def apply_marker_widths(table: QTableWidget) -> None:
    apply_column_policy(table, [68, 170, 420, 180], stretch_column=2)


def apply_route_widths(table: QTableWidget) -> None:
    apply_column_policy(table, [68, 520, 92, 92, 106], stretch_column=1)


def apply_comparison_widths(table: QTableWidget) -> None:
    apply_column_policy(table, [68, 86, 110, 110, 100], stretch_column=0)

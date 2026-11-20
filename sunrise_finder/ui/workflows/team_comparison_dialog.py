# -*- coding: utf-8 -*-
"""전체 팀 경로 비교 팝업."""
from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QLabel, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from sunrise_finder.ui.workflows.map_route_tables import (
    TEAM_COMPARISON_UI_COLUMNS, apply_comparison_widths, configure_table,
)


class TeamComparisonDialog(QDialog):
    """팀별 거리·시간·비용을 한 화면에서 비교하고 표시팀을 선택한다."""

    def __init__(
        self,
        rows: Sequence[dict[str, str]],
        on_team_selected: Callable[[str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_team_selected = on_team_selected
        self.setWindowTitle("팀별 경로 비교")
        self.resize(720, 420)

        layout = QVBoxLayout(self)
        note = QLabel(
            "전체 팀의 지점개수, 이동거리, 소요시간, 비용을 비교합니다. "
            "행을 더블클릭하면 해당 팀을 메인 화면에 표시합니다."
        )
        note.setWordWrap(True)
        note.setProperty("uiRole", "hintText")
        layout.addWidget(note)

        self.table = QTableWidget()
        self.table.setColumnCount(len(TEAM_COMPARISON_UI_COLUMNS))
        self.table.setHorizontalHeaderLabels(TEAM_COMPARISON_UI_COLUMNS)
        configure_table(self.table)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self._choose_row)
        layout.addWidget(self.table, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.set_rows(rows)

    def set_rows(self, rows: Sequence[dict[str, str]]) -> None:
        self.table.setRowCount(0)
        for row_data in rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [
                row_data.get("display_team", "-"),
                row_data.get("point_count", "0"),
                row_data.get("distance_km", "0.0"),
                row_data.get("duration_min", "0"),
                row_data.get("cost_won", "0"),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignCenter)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(row, col, item)
            first = self.table.item(row, 0)
            if first is not None:
                first.setData(Qt.UserRole, row_data.get("team", ""))
                first.setToolTip(row_data.get("tooltip", ""))
        apply_comparison_widths(self.table)

    def _choose_row(self, row: int, _column: int = 0) -> None:
        first = self.table.item(row, 0)
        team = first.data(Qt.UserRole) if first is not None else None
        if team:
            self._on_team_selected(str(team))

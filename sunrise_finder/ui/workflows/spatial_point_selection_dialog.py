# -*- coding: utf-8 -*-
"""Spatial-map survey point selection dialog."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from sunrise_finder.models import MapMarker
from sunrise_finder.ui.layout_utils import style_button


class SpatialPointSelectionDialog(QDialog):
    """Select which shared survey points are rendered in the spatial map."""

    def __init__(self, markers: list[MapMarker], selected_ids: set[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("공간분석 지도 지점 선택")
        self.resize(520, 520)
        self.list_widget = QListWidget()
        self.list_widget.setSelectionMode(QAbstractItemView.MultiSelection)
        for marker in markers:
            try:
                point_id = int(marker.point_id)
            except Exception:
                continue
            name = marker.name or f"지점 {point_id}"
            item = QListWidgetItem(f"{name}  ·  {marker.address or '-'}")
            item.setData(Qt.UserRole, point_id)
            item.setToolTip(f"지점ID {point_id}\n{marker.address or ''}")
            self.list_widget.addItem(item)
            if point_id in selected_ids:
                item.setSelected(True)

        hint = QLabel(
            "주소·좌표 변환에서 통합한 지점 중 공간분석 지도에 표시할 항목만 선택합니다. "
            "선택은 프로젝트에 저장되며 지도·경로 탭의 전체 지점에는 영향을 주지 않습니다."
        )
        hint.setWordWrap(True)
        hint.setProperty("uiRole", "hintText")

        select_all = QPushButton("전체 선택")
        clear_all = QPushButton("선택 해제")
        style_button(select_all, role="secondary", width=90)
        style_button(clear_all, role="secondary", width=90)
        select_all.clicked.connect(self.list_widget.selectAll)
        clear_all.clicked.connect(self.list_widget.clearSelection)
        controls = QHBoxLayout()
        controls.addWidget(select_all)
        controls.addWidget(clear_all)
        controls.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addLayout(controls)
        layout.addWidget(self.list_widget, 1)
        layout.addWidget(buttons)

    def selected_ids(self) -> list[int]:
        values: list[int] = []
        for item in self.list_widget.selectedItems():
            try:
                values.append(int(item.data(Qt.UserRole)))
            except Exception:
                pass
        return sorted(set(values))


__all__ = ["SpatialPointSelectionDialog"]

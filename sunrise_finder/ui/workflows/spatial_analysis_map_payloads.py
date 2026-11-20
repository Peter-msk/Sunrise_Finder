# -*- coding: utf-8 -*-
"""Spatial-analysis table helpers and map payload specialization."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

from sunrise_finder.ui.workflows.map_route_runtime import MapRuntimeMixin


class SpatialAnalysisMapPayloadMixin:
    @staticmethod
    def _configure_table(table: QTableWidget) -> None:
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(26)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setTextElideMode(Qt.ElideRight)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)

    @staticmethod
    def _item(value: object, center: bool = False) -> QTableWidgetItem:
        item = QTableWidgetItem(str(value))
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        if center:
            item.setTextAlignment(Qt.AlignCenter)
        return item

    def _marker_payloads(self) -> list[dict]:
        selected = {str(value) for value in getattr(self.shared_state, "spatial_marker_ids", [])}
        if not selected:
            return []
        return [
            row for row in MapRuntimeMixin._marker_payloads(self)
            if str(row.get("point_id", "")) in selected
        ]

    def _overlay_payloads(self) -> list[dict]:
        selected_result_ids = {
            result.result_id for result in self.shared_state.spatial_results
            if bool(getattr(result, "selected", True))
        }
        payloads: list[dict] = []
        for layer in self.shared_state.overlays:
            payload = layer.to_map_payload()
            if layer.analysis_role == "vworld_result":
                features = []
                for feature in payload.get("features", []):
                    props = feature.get("properties") if isinstance(feature, dict) else {}
                    result_id = str((props or {}).get("result_id", ""))
                    if result_id in selected_result_ids:
                        features.append(feature)
                payload["features"] = features
                payload["visible"] = bool(layer.visible and features)
            payloads.append(payload)
        return payloads

    def _route_payloads(self) -> list[dict]:
        return []

    def _photo_payloads(self) -> list[dict]:
        return MapRuntimeMixin._photo_payloads(self)

    def on_marker_action_from_map(self, payload: str) -> None:
        MapRuntimeMixin.on_marker_action_from_map(self, payload)

    def on_photo_thumbnail_requested(self, photo_id: str) -> None:
        MapRuntimeMixin.on_photo_thumbnail_requested(self, photo_id)

    def reload_map(self) -> None:
        self.reload_map_page()

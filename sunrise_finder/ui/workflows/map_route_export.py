# -*- coding: utf-8 -*-
"""지도·경로 탭의 CSV/GIS 내보내기 동작."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from sunrise_finder.constants import APP_FILE_BASENAME
from sunrise_finder.services.export_service import ExportService
from sunrise_finder.services.geo_export_service import export_geojson, export_kml
from sunrise_finder.utils.paths import app_base_dir, now_file_stamp, open_folder


class MapRouteExportMixin:
    def _save_csv_path(self, suffix: str) -> Path | None:
        default = app_base_dir() / f"{APP_FILE_BASENAME}_{suffix}_{now_file_stamp()}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "CSV 내보내기", str(default), "CSV Files (*.csv)")
        return Path(path) if path else None

    def export_selected_csv(self) -> None:
        choices = ["지점 목록", "경로계획 목록", "팀별 비교표", "GIS 지도 (GeoJSON)", "GIS 지도 (KML/구글어스)"]
        choice, ok = QInputDialog.getItem(self, "내보내기", "내보낼 내용을 선택하세요.", choices, 0, False)
        if not ok or not choice:
            return
        actions = {
            "지점 목록": self.export_markers_csv,
            "경로계획 목록": self.export_routes_csv,
            "팀별 비교표": self.export_summary_csv,
            "GIS 지도 (GeoJSON)": self.export_geojson_file,
            "GIS 지도 (KML/구글어스)": self.export_kml_file,
        }
        actions[choice]()

    def _save_geo_path(self, suffix: str, ext: str, filter_label: str) -> Path | None:
        default = app_base_dir() / f"{APP_FILE_BASENAME}_{suffix}_{now_file_stamp()}.{ext}"
        path, _ = QFileDialog.getSaveFileName(self, "GIS 내보내기", str(default), filter_label)
        return Path(path) if path else None

    def _has_gis_export_data(self) -> bool:
        return bool(self.shared_state.markers or self.shared_state.routes or self._route_overlay_layers())

    def export_geojson_file(self) -> None:
        if not self._has_gis_export_data():
            QMessageBox.warning(self, "내보낼 데이터 없음", "조사 지점, 경로 또는 사업구간 레이어가 있어야 GIS 파일을 내보낼 수 있습니다.")
            return
        path = self._save_geo_path("지도", "geojson", "GeoJSON (*.geojson)")
        if path:
            open_folder(export_geojson(path, self.shared_state.markers, self.shared_state.routes, self._route_overlay_layers()))

    def export_kml_file(self) -> None:
        if not self._has_gis_export_data():
            QMessageBox.warning(self, "내보낼 데이터 없음", "조사 지점, 경로 또는 사업구간 레이어가 있어야 GIS 파일을 내보낼 수 있습니다.")
            return
        path = self._save_geo_path("지도", "kml", "KML (*.kml)")
        if path:
            open_folder(export_kml(path, self.shared_state.markers, self.shared_state.routes, overlays=self._route_overlay_layers()))

    def export_markers_csv(self) -> None:
        path = self._save_csv_path("지점목록")
        if path:
            ExportService.export_markers(path, self.shared_state.markers)
            open_folder(path)

    def export_routes_csv(self) -> None:
        path = self._save_csv_path("경로계획")
        if path:
            ExportService.export_routes(path, self.shared_state.routes)
            open_folder(path)

    def export_summary_csv(self) -> None:
        path = self._save_csv_path("팀별비교표")
        if path:
            ExportService.export_team_summaries(path, self.shared_state.team_summaries)
            open_folder(path)

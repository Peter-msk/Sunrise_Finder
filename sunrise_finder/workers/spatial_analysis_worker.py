# -*- coding: utf-8 -*-
"""Asynchronous VWorld WFS and local spatial analysis worker."""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal

from ..clients.vworld_spatial import VWorldSpatialClient
from ..models import OverlayLayer, VWorldLayerSelection
from ..security.api_keys import load_api_key_map
from ..services.spatial_analysis_service import SpatialAnalysisService
from ..services.api_usage_tracker import begin_usage_snapshot, finish_usage_snapshot
from ..services.worker_error import worker_error_message


class SpatialAnalysisWorker(QThread):
    progress = Signal(int, int, str)
    completed = Signal(object, object)
    failed = Signal(str)
    cancelled = Signal(object, object)

    def __init__(
        self,
        source_layer: OverlayLayer,
        analysis_layer: OverlayLayer,
        selections: list[VWorldLayerSelection],
        max_features: int = 1000,
        analysis_mode: str = "both",
        parent=None,
    ):
        super().__init__(parent)
        self.source_layer = source_layer
        self.analysis_layer = analysis_layer
        self.selections = list(selections)
        self.analysis_mode = str(analysis_mode or "both")
        self.max_features = max(1, min(int(max_features), 1000))
        self._cancel_event = threading.Event()
        self.usage_delta: dict[str, dict[str, int]] = {}

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        before_usage = begin_usage_snapshot()
        try:
            keys, _ = load_api_key_map()
            client = VWorldSpatialClient(
                keys.get("VWORLD_API_KEY", ""),
                timeout=25,
                api_domain=keys.get("VWORLD_API_DOMAIN", ""),
            )
            results, layers = SpatialAnalysisService.query_and_analyze(
                client,
                self.source_layer,
                self.analysis_layer,
                self.selections,
                analysis_mode=self.analysis_mode,
                max_features=self.max_features,
                progress_callback=lambda current, total, name: self.progress.emit(current, total, name),
                cancel_callback=self._cancel_event.is_set,
            )
            self.usage_delta = finish_usage_snapshot(before_usage)
            if self._cancel_event.is_set():
                self.cancelled.emit(results, layers)
            else:
                self.completed.emit(results, layers)
        except Exception as exc:
            self.usage_delta = finish_usage_snapshot(before_usage)
            self.failed.emit(worker_error_message(exc, feature="spatial_analysis", provider="VWorld"))


__all__ = ["SpatialAnalysisWorker"]

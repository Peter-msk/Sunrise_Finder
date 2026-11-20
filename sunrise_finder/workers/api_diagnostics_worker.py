# -*- coding: utf-8 -*-
"""외부 API 통신 진단 QThread Worker."""
from __future__ import annotations

from threading import Event
from typing import Mapping

from PySide6.QtCore import QThread, Signal

from ..services.api_communication_service import ApiCommunicationService


class ApiDiagnosticsWorker(QThread):
    progress = Signal(int, int, str)
    finished_ok = Signal(object)
    error = Signal(str)

    def __init__(
        self,
        keys: Mapping[str, str],
        parent=None,
        *,
        deep_hub: bool = True,
        sample_address: str = ApiCommunicationService.DEFAULT_ADDRESS,
        sample_poi: str = ApiCommunicationService.DEFAULT_POI,
        configured_only: bool = True,
    ) -> None:
        super().__init__(parent)
        self.keys = dict(keys)
        self.deep_hub = bool(deep_hub)
        self.sample_address = str(sample_address or ApiCommunicationService.DEFAULT_ADDRESS).strip()
        self.sample_poi = str(sample_poi or ApiCommunicationService.DEFAULT_POI).strip()
        self.configured_only = bool(configured_only)
        self._cancel_event = Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            service = ApiCommunicationService(self.keys)
            report = service.run_all(
                progress_callback=lambda done, total, label: self.progress.emit(done, total, label),
                cancelled_callback=self._cancel_event.is_set,
                deep_hub=self.deep_hub,
                sample_address=self.sample_address,
                sample_poi=self.sample_poi,
                configured_only=self.configured_only,
            )
            self.finished_ok.emit(report)
        except Exception as exc:
            from ..security.sanitizer import safe_exception_message

            self.error.emit(safe_exception_message(exc))

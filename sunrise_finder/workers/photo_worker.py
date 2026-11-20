# -*- coding: utf-8 -*-
"""현장사진 EXIF/GPS 판독 백그라운드 Worker."""
from __future__ import annotations

from pathlib import Path
from threading import Event

from PySide6.QtCore import QThread, Signal

from ..services.photo_metadata_service import PhotoMetadataService
from ..services.worker_error import worker_error_message


class PhotoImportWorker(QThread):
    progress = Signal(int, int, str)
    finished_ok = Signal(object, object)  # records, errors
    cancelled = Signal(object, object)
    error = Signal(str)

    def __init__(self, paths, parent=None, max_workers: int = 4) -> None:
        super().__init__(parent)
        self.paths = [Path(p) for p in paths]
        self.max_workers = max(1, min(6, int(max_workers or 4)))
        self._cancel_event = Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            records, errors = PhotoMetadataService.read_many(
                self.paths,
                max_workers=self.max_workers,
                progress_callback=lambda done, total, name: self.progress.emit(done, total, name),
                cancel_callback=self._cancel_event.is_set,
            )
            if self._cancel_event.is_set():
                self.cancelled.emit(records, errors)
            else:
                self.finished_ok.emit(records, errors)
        except Exception as exc:
            self.error.emit(worker_error_message(exc, feature="photo_import"))

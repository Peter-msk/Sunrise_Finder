# -*- coding: utf-8 -*-
"""QWebEngine 지도 탭과 Python 상태를 연결하는 QWebChannel 브리지."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot


class WebMapBridge(QObject):
    """JavaScript 지도 UI에서 발생한 마커 선택 이벤트를 Python으로 전달한다."""

    markerActionReceived = Signal(str)
    mapLogReceived = Signal(str)
    photoThumbnailRequested = Signal(str)

    @Slot(str)
    def markerAction(self, payload: str) -> None:  # noqa: N802 - JS 공개 슬롯명 유지
        self.markerActionReceived.emit(str(payload or ""))

    @Slot(str)
    def log(self, message: str) -> None:
        self.mapLogReceived.emit(str(message or ""))

    @Slot(str)
    def requestPhotoThumbnail(self, photo_id: str) -> None:  # noqa: N802 - JS 공개 슬롯명 유지
        self.photoThumbnailRequested.emit(str(photo_id or ""))

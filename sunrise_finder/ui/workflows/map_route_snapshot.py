# -*- coding: utf-8 -*-
"""Rendered WebEngine route-map snapshot support.

Separated from ``map_route`` so the UI workflow stays within the project
module-size gate while preserving the existing snapshot contract.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication


class MapRouteSnapshotMixin:
    """Capture a visible route map and reject blank WebEngine frames."""
    @staticmethod
    def _snapshot_delay(milliseconds: int) -> None:
        """Keep the Qt event loop alive while WebEngine finishes painting."""
        loop = QEventLoop()
        QTimer.singleShot(max(0, int(milliseconds)), loop.quit)
        loop.exec()

    @staticmethod
    def _snapshot_has_visible_content(pixmap) -> bool:
        """Reject the all-white frame returned when a hidden WebEngine is grabbed.

        The route map is generally light, so a sparse grid is sampled instead of
        requiring dark pixels across the whole image. Borders alone are not enough
        to pass: at least five percent of samples must differ from near-white.
        """
        if pixmap is None or pixmap.isNull() or pixmap.width() < 64 or pixmap.height() < 64:
            return False
        image = pixmap.toImage()
        if image.isNull():
            return False
        columns = 24
        rows = 18
        total = 0
        visible = 0
        width = max(1, image.width())
        height = max(1, image.height())
        for row in range(rows):
            y = min(height - 1, int((row + 0.5) * height / rows))
            for column in range(columns):
                x = min(width - 1, int((column + 0.5) * width / columns))
                color = image.pixelColor(x, y)
                total += 1
                if color.alpha() > 8 and (color.red() < 245 or color.green() < 245 or color.blue() < 245):
                    visible += 1
        return visible >= max(18, total // 20)

    def _snapshot_document_ready(self) -> bool:
        if self.map_view is None or not self.map_ready:
            return False
        state = {"ready": False}
        loop = QEventLoop()

        def completed(value) -> None:
            state["ready"] = bool(value)
            if loop.isRunning():
                loop.quit()

        expression = (
            "Boolean(document.readyState === 'complete' && document.body && "
            "window.SunriseFinderMap)"
        )
        try:
            self.map_view.page().runJavaScript(expression, completed)
            QTimer.singleShot(450, loop.quit)
            loop.exec()
        except (RuntimeError, AttributeError):
            return False
        return bool(state["ready"])

    def save_snapshot(self, path: Path) -> tuple[bool, str]:
        """Save a rendered route-map frame instead of a hidden white surface.

        QWebEngineView may return a blank image when its parent tab has not been
        exposed. MainWindow temporarily activates this tab, and this method then
        waits for DOM/map readiness, forces a resize, and rejects blank captures.
        """
        self.ensure_map_initialized()
        deadline_ms = 7000
        elapsed_ms = 0
        while (self.map_view is None or not self.map_ready) and elapsed_ms < deadline_ms:
            self._snapshot_delay(100)
            elapsed_ms += 100
        if self.map_view is None:
            return False, "지도 엔진을 준비하지 못했습니다. 지도 탭을 연 뒤 다시 저장하세요."
        if not self.map_ready:
            return False, "지도 페이지 로딩이 끝나지 않았습니다. 인터넷 연결을 확인한 뒤 다시 저장하세요."
        if not self.map_view.isVisible():
            return False, "지도 화면이 보이지 않아 캡처할 수 없습니다. 창 최소화를 해제한 뒤 다시 저장하세요."

        try:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.notify_map_visible()
            for _attempt in range(10):
                if self._snapshot_document_ready():
                    break
                self._snapshot_delay(150)
            self._run_map_js(
                "if(window.SunriseFinderMap && typeof window.SunriseFinderMap.resizeMap === 'function')"
                "{window.SunriseFinderMap.resizeMap();}"
            )
            self._snapshot_delay(650)

            last_pixmap = None
            for _attempt in range(5):
                QApplication.processEvents()
                last_pixmap = self.map_view.grab()
                if self._snapshot_has_visible_content(last_pixmap):
                    if last_pixmap.save(str(path), "PNG"):
                        return True, str(path)
                    return False, "PNG 이미지 저장에 실패했습니다."
                self._run_map_js(
                    "if(window.SunriseFinderMap && typeof window.SunriseFinderMap.resizeMap === 'function')"
                    "{window.SunriseFinderMap.resizeMap();}"
                )
                self._snapshot_delay(450)
            return False, "지도 렌더링이 흰 화면으로 감지되어 저장하지 않았습니다. 지도 타일 표시 후 다시 시도하세요."
        except Exception as exc:
            return False, str(exc)

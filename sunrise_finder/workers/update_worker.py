# -*- coding: utf-8 -*-
"""업데이트·공지 조회와 다운로드를 UI 스레드 밖에서 수행한다."""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from sunrise_finder.update.manager import CombinedCheckResult, UpdateCheckResult, UpdateManager
from sunrise_finder.services.worker_error import worker_error_message
from sunrise_finder.services.errors import WorkerCancelledError


class UpdateWorker(QThread):
    check_finished = Signal(object)
    download_progress = Signal(int, int)
    download_finished = Signal(object)
    failed = Signal(str)

    def __init__(self, manager: UpdateManager, action: str, update_result: UpdateCheckResult | None = None, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.action = str(action)
        self.update_result = update_result

    def run(self) -> None:
        try:
            if self.action == "check":
                result: CombinedCheckResult = self.manager.check_all()
                self.check_finished.emit(result)
                return
            if self.action == "download":
                if self.update_result is None:
                    raise RuntimeError("업데이트 확인 결과가 없습니다.")
                path = self.manager.download_and_verify(
                    self.update_result,
                    progress_callback=lambda done, total: self.download_progress.emit(int(done), int(total)),
                    cancel_callback=self.isInterruptionRequested,
                )
                if self.isInterruptionRequested():
                    raise WorkerCancelledError("업데이트 다운로드가 취소되었습니다.", feature="update_download")
                self.download_finished.emit(path)
                return
            raise RuntimeError(f"알 수 없는 업데이트 작업입니다: {self.action}")
        except Exception as exc:
            self.failed.emit(worker_error_message(exc, feature=f"update_{self.action}"))

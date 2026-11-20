# -*- coding: utf-8 -*-
"""단건 주소·장소 검색 백그라운드 Worker."""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from ..services.search_service import AddressSearchService
from ..services.worker_error import worker_error_message


class SingleSearchWorker(QThread):
    finished_ok = Signal(object)
    error = Signal(str)

    def __init__(
        self,
        value: str,
        row_id: int,
        vworld_key: str,
        juso_key: str,
        public_data_key: str,
        kakao_key: str,
        tmap_key: str,
        historical_mode: bool = False,
        search_preference: str = "auto",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.value = value
        self.row_id = row_id
        self.keys = (vworld_key, juso_key, public_data_key, kakao_key, tmap_key)
        self.historical_mode = bool(historical_mode)
        self.search_preference = search_preference or "auto"

    def run(self) -> None:
        try:
            service = AddressSearchService(
                *self.keys,
                historical_mode=self.historical_mode,
                search_preference=self.search_preference,
                interactive=True,
            )
            self.finished_ok.emit(service.search_any(self.value, self.row_id))
        except Exception as exc:
            self.error.emit(worker_error_message(exc, feature="single_search"))

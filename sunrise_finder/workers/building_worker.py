# -*- coding: utf-8 -*-
"""건축HUB 건축물대장 제한형 병렬 조회 Worker."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from copy import deepcopy
from threading import Event, local
from typing import Iterable, List

from PySide6.QtCore import QThread, Signal

from ..models import SurveyPoint
from ..services.building_register_service import BuildingRegisterService
from ..services.performance_metrics import performance_metrics
from ..services.api_usage_tracker import begin_usage_snapshot, finish_usage_snapshot
from ..services.worker_error import worker_error_message


class BuildingRegisterWorker(QThread):
    finished_ok = Signal(object)
    progress = Signal(int, int, str, str)
    cancelled = Signal(object)
    error = Signal(str)

    def __init__(
        self,
        points: Iterable[SurveyPoint],
        public_data_key: str,
        juso_key: str = "",
        operations=None,
        parent=None,
        max_workers: int = 2,
        operation_workers: int = 2,
    ) -> None:
        super().__init__(parent)
        self.points: List[SurveyPoint] = deepcopy(list(points))
        self.public_data_key = public_data_key
        self.juso_key = juso_key
        self.operations = list(operations) if operations is not None else None
        self.max_workers = max(1, min(4, int(max_workers or 2)))
        self.operation_workers = max(1, min(4, int(operation_workers or 2)))
        self.effective_point_workers = self.max_workers
        self.effective_operation_workers = self.operation_workers
        self._cancel_event = Event()
        self._local = local()
        self.usage_delta: dict[str, dict[str, int]] = {}

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def _service(self) -> BuildingRegisterService:
        service = getattr(self._local, "service", None)
        if service is None:
            service = BuildingRegisterService(self.public_data_key, juso_key=self.juso_key)
            self._local.service = service
        return service

    def _query(self, index: int, point: SurveyPoint):
        import time
        started = time.perf_counter()
        if self._cancel_event.is_set():
            return index, self._service().make_placeholder(point, "사용자중지", "조회 시작 전 중지됨")
        name = point.name or f"지점 {point.point_id}"

        def operation_progress(done: int, total: int, label: str) -> None:
            # 포인트 진행률은 유지하면서 현재 대지·업무 진행상태를 사용자에게 보여준다.
            self.progress.emit(index, max(1, len(self.points)), name, f"{label} ({done}/{total})")

        row = self._service().query_point(
            point,
            operations=self.operations,
            cancel_callback=self._cancel_event.is_set,
            progress_callback=operation_progress,
            operation_workers=self.effective_operation_workers,
        )
        performance_metrics().record(
            "worker", "building_point", (time.perf_counter() - started) * 1000.0,
            ok=str(row.status).startswith("조회성공"), status=row.status,
        )
        return index, row

    def run(self) -> None:
        rows_by_index = {}
        before_usage = begin_usage_snapshot()
        try:
            total = len(self.points)
            if total == 0:
                self.finished_ok.emit([])
                return
            # 공급자 전체 요청 시작률은 2 req/s로 제한한다. 지점과 업무를 각각 최대
            # 2개까지만 겹쳐 네트워크 응답 대기시간을 숨기되 폭주하지 않게 한다.
            if total <= 2:
                self.effective_point_workers = 1
            else:
                self.effective_point_workers = min(2, self.max_workers, total)
            self.effective_operation_workers = min(2, self.operation_workers)
            completed = 0
            with ThreadPoolExecutor(max_workers=self.effective_point_workers, thread_name_prefix="sf-hub-point") as executor:
                futures: dict[Future, tuple[int, SurveyPoint]] = {}
                for index, point in enumerate(self.points):
                    if self._cancel_event.is_set():
                        break
                    name = point.name or f"지점 {point.point_id}"
                    self.progress.emit(completed, total, name, "조회 대기")
                    futures[executor.submit(self._query, index, point)] = (index, point)

                for future in as_completed(futures):
                    index, point = futures[future]
                    name = point.name or f"지점 {point.point_id}"
                    try:
                        resolved_index, row = future.result()
                    except Exception as exc:
                        resolved_index = index
                        row = BuildingRegisterService.make_placeholder(point, "조회오류", str(exc))
                    rows_by_index[resolved_index] = row
                    completed += 1
                    self.progress.emit(completed, total, name, row.status)
                    if self._cancel_event.is_set():
                        for pending in futures:
                            if not pending.done():
                                pending.cancel()
                        break

            rows = [rows_by_index[i] for i in sorted(rows_by_index)]
            self.usage_delta = finish_usage_snapshot(before_usage)
            if self._cancel_event.is_set():
                self.cancelled.emit(rows)
            else:
                self.finished_ok.emit(rows)
        except Exception as exc:
            self.usage_delta = finish_usage_snapshot(before_usage)
            self.error.emit(worker_error_message(exc, feature="building_hub"))

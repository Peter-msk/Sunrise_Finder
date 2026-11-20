# -*- coding: utf-8 -*-
"""주소·좌표 대량처리 Worker.

v1.3.0부터 입력 행을 제한형 병렬로 처리한다. 공급자 API와 SQLite를 보호하기
위해 무제한 스레드를 만들지 않으며 안정/빠른 모드별 상한을 적용한다.
완료 순서가 달라도 UI와 최종 결과는 원본 입력 순서를 유지한다.
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from copy import deepcopy
import threading
from typing import Any, Dict, List, Tuple

from PySide6.QtCore import QThread, Signal

from ..constants import STATUS_FAIL_PREFIX, STATUS_PENDING_STOP, STATUS_SUCCESS_PREFIX
from ..models import ApiLog, BatchState, SearchResult
from ..services.performance_metrics import performance_metrics
from ..services.search_service import AddressSearchService
from ..services.worker_error import worker_error_message
from ..utils.text import build_search_key, looks_like_coordinate


class BatchWorker(QThread):
    progress = Signal(int, int, int, int, str)  # current, total, success, failed, current_value
    row_done = Signal(object)
    finished_state = Signal(object)
    error = Signal(str)

    WORKERS_BY_MODE = {"stable": 2, "fast": 4, "high": 6}

    def __init__(
        self,
        items: List[Tuple[int, str] | Tuple[int, str, str]],
        vworld_key: str,
        juso_key: str,
        public_data_key: str = "",
        kakao_key: str = "",
        tmap_key: str = "",
        speed_mode: str = "stable",
        historical_mode: bool = False,
        validate_legal_dong: bool = False,
        search_preference: str = "auto",
        max_workers: int | None = None,
    ):
        super().__init__()
        self.items = items
        self.vworld_key = vworld_key
        self.juso_key = juso_key
        self.public_data_key = public_data_key
        self.kakao_key = kakao_key
        self.tmap_key = tmap_key
        self.speed_mode = str(speed_mode or "stable").lower()
        self.historical_mode = bool(historical_mode)
        self.validate_legal_dong = bool(validate_legal_dong)
        self.search_preference = str(search_preference or "auto")
        default_workers = self.WORKERS_BY_MODE.get(self.speed_mode, 2)
        self.max_workers = max(1, min(8, int(max_workers or default_workers)))
        self.cancel_requested = False
        self._cancel_event = threading.Event()
        self._thread_local = threading.local()

    @staticmethod
    def _unpack_item(item: Any) -> tuple[int, str, str]:
        try:
            row_id = int(item[0])
            value = str(item[1] or "")
            point_name = str(item[2] or "").strip() if len(item) >= 3 else ""
        except Exception:
            row_id, value, point_name = 0, str(item or ""), ""
        return row_id, value, point_name

    @staticmethod
    def _apply_point_name(state: BatchState, point_name: str, row_id: int) -> None:
        clean = str(point_name or "").strip()
        for offset, result in enumerate(state.results):
            if clean:
                result.point_name = clean if len(state.results) == 1 else f"{clean}-{offset + 1}"
            elif not result.point_name:
                result.point_name = f"지점 {row_id}"

    def request_cancel(self) -> None:
        self.cancel_requested = True
        self._cancel_event.set()

    def _service(self) -> AddressSearchService:
        service = getattr(self._thread_local, "service", None)
        if service is None:
            service = AddressSearchService(
                self.vworld_key,
                self.juso_key,
                self.public_data_key,
                self.kakao_key,
                self.tmap_key,
                speed_mode=self.speed_mode,
                historical_mode=self.historical_mode,
                validate_legal_dong=self.validate_legal_dong,
                search_preference=self.search_preference,
            )
            self._thread_local.service = service
        return service

    def _search_job(self, item: tuple[int, str, str]) -> BatchState:
        row_id, value, point_name = item
        if self._cancel_event.is_set():
            return self._cancel_state(row_id, value, point_name)
        import time
        started = time.perf_counter()
        try:
            state = self._service().search_any(value, row_id)
            self._apply_point_name(state, point_name, row_id)
            performance_metrics().record(
                "worker", "address_row", (time.perf_counter() - started) * 1000.0,
                ok=any(str(r.status).startswith(STATUS_SUCCESS_PREFIX) for r in state.results),
                status=state.results[0].status if state.results else "empty",
            )
            return state
        except Exception as exc:
            performance_metrics().record(
                "worker", "address_row", (time.perf_counter() - started) * 1000.0,
                ok=False, status=type(exc).__name__,
            )
            result = SearchResult(
                row_id=row_id,
                original_input=value,
                input_type="주소" if not looks_like_coordinate(value) else "좌표",
                status="실패_처리오류",
                method="병렬작업",
                memo=str(exc),
                point_name=point_name or f"지점 {row_id}",
            )
            return BatchState(
                results=[result],
                api_logs=[ApiLog(row_id, "병렬 행 처리", "LOCAL", value, "EXCEPTION", 0, "", str(exc))],
            )

    @staticmethod
    def _cancel_state(row_id: int, value: str, point_name: str) -> BatchState:
        result = SearchResult(
            row_id=row_id,
            original_input=value,
            input_type="주소" if not looks_like_coordinate(value) else "좌표",
            status=STATUS_PENDING_STOP,
            method="사용자중지",
            memo="사용자 중지로 처리하지 않음",
            point_name=point_name or f"지점 {row_id}",
        )
        return BatchState(
            results=[result],
            api_logs=[ApiLog(row_id, "사용자중지", "LOCAL", value, "CANCELLED", 0, "", "미처리")],
        )

    @classmethod
    def _clone_duplicate(
        cls,
        base_state: BatchState,
        *,
        row_id: int,
        value: str,
        point_name: str,
        representative_row_id: int,
        representative_key: str,
    ) -> BatchState:
        state = deepcopy(base_state)
        for offset, result in enumerate(state.results):
            result.row_id = row_id
            result.original_input = value
            result.duplicate_status = "중복주소_대표결과재사용"
            result.representative_row_id = str(representative_row_id)
            result.memo = (result.memo + " | " if result.memo else "") + f"중복주소 병합 처리: 대표행 {representative_row_id}번 결과 재사용"
            result.point_name = (
                point_name if len(state.results) == 1 else f"{point_name}-{offset + 1}"
            ) if point_name else (result.point_name or f"지점 {row_id}")
        for log in state.api_logs:
            log.row_id = row_id
        state.api_logs = [ApiLog(
            row_id, "중복 캐시 재사용", "LOCAL_CACHE", value, "CACHE_HIT", 1,
            state.results[0].matched_address if state.results else "", f"대표행 {representative_row_id}",
        )]
        for candidate in state.candidates:
            candidate.row_id = row_id
            candidate.original_input = value
        for candidate in state.provider_candidates:
            candidate.row_id = row_id
            candidate.original_input = value
        state.dedup_rows = [[
            representative_key,
            str([row_id]),
            value,
            representative_row_id,
            "1차_동일검색키_결과재사용",
            state.results[0].matched_address if state.results else "",
            f"{state.results[0].x},{state.results[0].y}" if state.results and (state.results[0].x or state.results[0].y) else "",
        ]]
        return state

    @staticmethod
    def _sort_state(state: BatchState) -> None:
        state.results.sort(key=lambda x: int(getattr(x, "row_id", 0) or 0))
        state.api_logs.sort(key=lambda x: (int(getattr(x, "row_id", 0) or 0), str(getattr(x, "created_at", ""))))
        state.candidates.sort(key=lambda x: (int(getattr(x, "row_id", 0) or 0), int(getattr(x, "candidate_no", 0) or 0)))
        state.provider_candidates.sort(key=lambda x: (int(getattr(x, "row_id", 0) or 0), int(getattr(x, "candidate_no", 0) or 0)))

    def run(self) -> None:
        try:
            unpacked = [self._unpack_item(item) for item in self.items]
            total = len(unpacked)
            if total == 0:
                self.finished_state.emit(BatchState())
                return

            # 같은 주소는 대표행만 API 호출하고 나머지는 결과를 복제한다.
            representatives: Dict[str, int] = {}
            duplicate_of: Dict[int, tuple[int, str]] = {}
            unique_positions: list[int] = []
            for pos, (row_id, value, _name) in enumerate(unpacked):
                key = f"COORD::{row_id}" if looks_like_coordinate(value) else build_search_key(value)
                if not looks_like_coordinate(value) and key in representatives:
                    duplicate_of[pos] = (representatives[key], key)
                else:
                    representatives[key] = pos
                    unique_positions.append(pos)

            final_state = BatchState()
            completed_unique: Dict[int, BatchState] = {}
            resolved: Dict[int, BatchState] = {}
            emitted: set[int] = set()
            next_emit = 0
            success = 0
            failed = 0
            completed_count = 0

            with ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="sf-address") as executor:
                futures: Dict[Future, int] = {
                    executor.submit(self._search_job, unpacked[pos]): pos for pos in unique_positions
                }
                for future in as_completed(futures):
                    pos = futures[future]
                    if self._cancel_event.is_set() and future.cancelled():
                        continue
                    try:
                        state = future.result()
                    except Exception:
                        row_id, value, point_name = unpacked[pos]
                        state = self._cancel_state(row_id, value, point_name) if self._cancel_event.is_set() else self._search_job(unpacked[pos])
                    completed_unique[pos] = state
                    resolved[pos] = state

                    # 대표행 완료 시 연결된 중복행도 즉시 생성할 수 있다.
                    for dup_pos, (rep_pos, key) in list(duplicate_of.items()):
                        if rep_pos == pos and dup_pos not in resolved:
                            row_id, value, point_name = unpacked[dup_pos]
                            rep_row_id = unpacked[rep_pos][0]
                            resolved[dup_pos] = self._clone_duplicate(
                                state,
                                row_id=row_id,
                                value=value,
                                point_name=point_name,
                                representative_row_id=rep_row_id,
                                representative_key=key,
                            )

                    # 입력 순서를 유지하면서 준비된 행만 연속 emit한다.
                    while next_emit < total and next_emit in resolved:
                        ready = resolved[next_emit]
                        final_state.extend(ready)
                        self.row_done.emit(ready)
                        emitted.add(next_emit)
                        completed_count += 1
                        for result in ready.results:
                            if str(result.status).startswith(STATUS_SUCCESS_PREFIX):
                                success += 1
                            elif str(result.status).startswith(STATUS_FAIL_PREFIX) or str(result.status).startswith("미처리"):
                                failed += 1
                        current_value = unpacked[next_emit][1]
                        self.progress.emit(completed_count, total, success, failed, current_value)
                        next_emit += 1

                    if self._cancel_event.is_set():
                        for pending in futures:
                            if not pending.done():
                                pending.cancel()
                        break

            # 중지되었거나 대표 작업이 끝나지 못한 모든 행을 미처리로 채운다.
            for pos in range(total):
                if pos in emitted:
                    continue
                row_id, value, point_name = unpacked[pos]
                if pos in resolved and not self._cancel_event.is_set():
                    state = resolved[pos]
                elif pos in duplicate_of and duplicate_of[pos][0] in completed_unique and not self._cancel_event.is_set():
                    rep_pos, key = duplicate_of[pos]
                    state = self._clone_duplicate(
                        completed_unique[rep_pos], row_id=row_id, value=value, point_name=point_name,
                        representative_row_id=unpacked[rep_pos][0], representative_key=key,
                    )
                else:
                    state = self._cancel_state(row_id, value, point_name)
                final_state.extend(state)
                self.row_done.emit(state)
                completed_count += 1
                for result in state.results:
                    if str(result.status).startswith(STATUS_SUCCESS_PREFIX):
                        success += 1
                    else:
                        failed += 1
                self.progress.emit(completed_count, total, success, failed, value)

            self._sort_state(final_state)
            self.finished_state.emit(final_state)
        except Exception as exc:
            self.error.emit(worker_error_message(exc, feature="batch_search"))

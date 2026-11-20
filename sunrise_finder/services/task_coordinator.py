# -*- coding: utf-8 -*-
"""Process-local task state, cancellation and failed-item retry registry.

The coordinator owns shared state/cancellation requests only. Workers keep execution
resources, provider concurrency and partial-result semantics.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from threading import RLock
from typing import Any, Callable
from uuid import uuid4


FINAL_STATES = {"SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED"}


@dataclass
class TaskState:
    task_id: str
    task_type: str
    status: str = "RUNNING"
    progress: int = 0
    total: int = 0
    current_item: str = ""
    completed_count: int = 0
    failed_count: int = 0
    partial_results: int = 0
    retry_payloads: list[dict[str, Any]] = field(default_factory=list)
    cancellation_token: str = field(default_factory=lambda: uuid4().hex[:16])
    cancel_requested: bool = False
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: str = ""


class TaskCoordinator:
    def __init__(self, max_history: int = 120) -> None:
        self._lock = RLock()
        self._tasks: dict[str, TaskState] = {}
        self._order: list[str] = []
        self._cancel_callbacks: dict[str, Callable[[], None]] = {}
        self._max_history = max(20, int(max_history))

    def begin(self, task_type: str, *, total: int = 0, task_id: str = "", cancel_callback: Callable[[], None] | None = None) -> str:
        task_id = task_id or uuid4().hex[:12]
        state = TaskState(task_id=task_id, task_type=str(task_type), total=max(0, int(total)))
        with self._lock:
            self._tasks[task_id] = state
            self._order.append(task_id)
            if cancel_callback is not None:
                self._cancel_callbacks[task_id] = cancel_callback
            self._trim()
        return task_id

    def update(self, task_id: str, *, progress: int | None = None, total: int | None = None, current_item: str | None = None, completed_count: int | None = None, failed_count: int | None = None, partial_results: int | None = None) -> None:
        with self._lock:
            state = self._tasks.get(task_id)
            if state is None or state.status in FINAL_STATES:
                return
            if progress is not None:
                state.progress = max(0, int(progress))
            if total is not None:
                state.total = max(0, int(total))
            if current_item is not None:
                state.current_item = str(current_item)[:300]
            if completed_count is not None:
                state.completed_count = max(0, int(completed_count))
            if failed_count is not None:
                state.failed_count = max(0, int(failed_count))
            if partial_results is not None:
                state.partial_results = max(0, int(partial_results))

    def add_retry(self, task_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            state = self._tasks.get(task_id)
            if state is not None:
                state.retry_payloads.append(dict(payload))

    def request_cancel(self, task_id: str) -> bool:
        callback: Callable[[], None] | None = None
        with self._lock:
            state = self._tasks.get(task_id)
            if state is None or state.status in FINAL_STATES:
                return False
            state.cancel_requested = True
            callback = self._cancel_callbacks.get(task_id)
        if callback is not None:
            try:
                callback()
            except Exception:
                # The shared state still records a cooperative cancellation request.
                # Legacy worker callbacks are best-effort; callers may fall back to
                # requestInterruption() without losing the coordinator intent.
                pass
        return True

    def cancel_all_active(self) -> int:
        with self._lock:
            task_ids = [task_id for task_id in self._order if self._tasks[task_id].status not in FINAL_STATES]
        requested = 0
        for task_id in task_ids:
            if self.request_cancel(task_id):
                requested += 1
        return requested

    def finish(self, task_id: str, status: str = "SUCCEEDED", *, failed_count: int | None = None, partial_results: int | None = None) -> None:
        normalized = str(status or "SUCCEEDED").upper()
        if normalized not in FINAL_STATES:
            normalized = "FAILED"
        with self._lock:
            state = self._tasks.get(task_id)
            if state is None or state.status in FINAL_STATES:
                return
            state.status = normalized
            if failed_count is not None:
                state.failed_count = max(0, int(failed_count))
            if partial_results is not None:
                state.partial_results = max(0, int(partial_results))
            if state.total and normalized == "SUCCEEDED":
                state.progress = state.total
            state.finished_at = datetime.now().isoformat(timespec="seconds")
            self._cancel_callbacks.pop(task_id, None)

    def active(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(self._tasks[task_id]) for task_id in self._order if self._tasks[task_id].status not in FINAL_STATES]

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            ids = self._order[-max(1, int(limit)):]
            return [asdict(self._tasks[task_id]) for task_id in reversed(ids)]

    def retry_items(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock:
            state = self._tasks.get(task_id)
            return list(state.retry_payloads) if state else []

    def _trim(self) -> None:
        while len(self._order) > self._max_history:
            oldest = self._order.pop(0)
            self._tasks.pop(oldest, None)
            self._cancel_callbacks.pop(oldest, None)


_COORDINATOR = TaskCoordinator()


def task_coordinator() -> TaskCoordinator:
    return _COORDINATOR


def bind_qthread(worker: Any, task_type: str, *, total: int = 0) -> str:
    """Attach generic Qt worker lifecycle/progress/cancellation to the coordinator."""
    coordinator = task_coordinator()
    cancel_callback = getattr(worker, "request_cancel", None)
    if not callable(cancel_callback):
        cancel_callback = getattr(worker, "requestInterruption", None)
    task_id = coordinator.begin(task_type, total=total, cancel_callback=cancel_callback if callable(cancel_callback) else None)

    progress_signal = getattr(worker, "progress", None)
    if progress_signal is not None:
        def on_progress(*args):
            progress = int(args[0]) if args and isinstance(args[0], int) else 0
            total_value = int(args[1]) if len(args) > 1 and isinstance(args[1], int) else total
            current_item = ""
            for value in reversed(args[2:]):
                if isinstance(value, str) and value:
                    current_item = value
                    break
            coordinator.update(task_id, progress=progress, total=total_value, current_item=current_item)
        try:
            progress_signal.connect(on_progress)
        except (AttributeError, RuntimeError, TypeError):
            pass

    for name, status in (("finished_ok", "SUCCEEDED"), ("finished_state", "SUCCEEDED"), ("completed", "SUCCEEDED"), ("cancelled", "CANCELLED"), ("error", "FAILED"), ("failed", "FAILED")):
        signal = getattr(worker, name, None)
        if signal is None:
            continue
        try:
            signal.connect(lambda *args, _status=status: coordinator.finish(task_id, _status))
        except (AttributeError, RuntimeError, TypeError):
            continue

    finished_signal = getattr(worker, "finished", None)
    if finished_signal is not None:
        try:
            finished_signal.connect(lambda: coordinator.finish(task_id, "SUCCEEDED"))
        except (AttributeError, RuntimeError, TypeError):
            pass
    try:
        setattr(worker, "task_id", task_id)
    except (AttributeError, RuntimeError, TypeError):
        pass
    return task_id

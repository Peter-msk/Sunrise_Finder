# -*- coding: utf-8 -*-
"""Sunrise Finder 경량 성능 계측기.

API 키·주소·Cookie 같은 원문은 저장하지 않고 작업 종류와 호스트, 소요시간,
성공/실패 여부만 집계한다. 네트워크/Worker/UI 병목을 추측이 아니라 수치로
확인하기 위한 프로세스 내 진단용이며 프로젝트 파일에는 자동 저장하지 않는다.
"""
from __future__ import annotations

from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass, asdict
import math
import threading
import time
from typing import Deque, Dict, Iterable, Iterator


@dataclass(frozen=True)
class MetricSample:
    category: str
    name: str
    elapsed_ms: float
    ok: bool = True
    status: str = ""
    retries: int = 0
    size: int = 0
    gate_wait_ms: float = 0.0
    created_monotonic: float = 0.0


class PerformanceMetrics:
    """최근 표본과 누적 통계를 보관하는 thread-safe 계측기."""

    def __init__(self, max_samples: int = 4000) -> None:
        self._lock = threading.RLock()
        self._samples: Deque[MetricSample] = deque(maxlen=max(200, int(max_samples)))
        self._counters: Dict[str, int] = defaultdict(int)

    def record(
        self,
        category: str,
        name: str,
        elapsed_ms: float,
        *,
        ok: bool = True,
        status: str = "",
        retries: int = 0,
        size: int = 0,
        gate_wait_ms: float = 0.0,
    ) -> None:
        sample = MetricSample(
            category=str(category or "other"),
            name=str(name or "unknown"),
            elapsed_ms=max(0.0, float(elapsed_ms or 0.0)),
            ok=bool(ok),
            status=str(status or "")[:80],
            retries=max(0, int(retries or 0)),
            size=max(0, int(size or 0)),
            gate_wait_ms=max(0.0, float(gate_wait_ms or 0.0)),
            created_monotonic=time.monotonic(),
        )
        with self._lock:
            self._samples.append(sample)
            key = f"{sample.category}:{sample.name}"
            self._counters[f"{key}:count"] += 1
            self._counters[f"{key}:success" if sample.ok else f"{key}:failure"] += 1
            self._counters[f"{key}:retries"] += sample.retries
            self._counters[f"{key}:size"] += sample.size
            self._counters[f"{key}:gate_wait_ms"] += int(round(sample.gate_wait_ms))

    def increment(self, category: str, name: str, amount: int = 1) -> None:
        with self._lock:
            self._counters[f"{category}:{name}"] += int(amount)

    @contextmanager
    def timer(self, category: str, name: str, **meta) -> Iterator[None]:
        started = time.perf_counter()
        ok = True
        status = ""
        try:
            yield
        except Exception as exc:
            ok = False
            status = type(exc).__name__
            raise
        finally:
            self.record(
                category,
                name,
                (time.perf_counter() - started) * 1000.0,
                ok=ok,
                status=status,
                retries=int(meta.get("retries", 0) or 0),
                size=int(meta.get("size", 0) or 0),
            )

    @staticmethod
    def _percentile(values: Iterable[float], percentile: float) -> float:
        ordered = sorted(float(v) for v in values)
        if not ordered:
            return 0.0
        if len(ordered) == 1:
            return ordered[0]
        rank = (len(ordered) - 1) * max(0.0, min(1.0, percentile))
        lo = int(math.floor(rank))
        hi = int(math.ceil(rank))
        if lo == hi:
            return ordered[lo]
        weight = rank - lo
        return ordered[lo] * (1.0 - weight) + ordered[hi] * weight

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            samples = list(self._samples)
            counters = dict(self._counters)
        grouped: Dict[str, list[MetricSample]] = defaultdict(list)
        for sample in samples:
            grouped[f"{sample.category}:{sample.name}"].append(sample)
        rows: Dict[str, Dict[str, object]] = {}
        for key, group in grouped.items():
            values = [s.elapsed_ms for s in group]
            rows[key] = {
                "count": len(group),
                "success": sum(1 for s in group if s.ok),
                "failure": sum(1 for s in group if not s.ok),
                "avg_ms": round(sum(values) / max(1, len(values)), 2),
                "p50_ms": round(self._percentile(values, 0.50), 2),
                "p95_ms": round(self._percentile(values, 0.95), 2),
                "max_ms": round(max(values, default=0.0), 2),
                "retries": sum(s.retries for s in group),
                "size": sum(s.size for s in group),
                "gate_wait_ms": round(sum(s.gate_wait_ms for s in group), 2),
            }
        return {
            "groups": rows,
            "counters": counters,
            "recent": [asdict(s) for s in samples[-100:]],
        }


    def to_text(self) -> str:
        snap = self.snapshot()
        lines = ["Sunrise Finder 성능 진단", "=" * 32]
        groups = snap.get("groups", {})
        if not groups:
            lines.append("아직 수집된 성능 표본이 없습니다.")
            return "\n".join(lines)
        lines.append("구분 | 건수 | 성공/실패 | 평균 | P50 | P95 | 최대 | 재시도 | 크기")
        for key, row in sorted(groups.items(), key=lambda item: (-float(item[1].get("p95_ms", 0.0)), item[0])):
            lines.append(
                f"{key} | {row.get('count', 0)} | {row.get('success', 0)}/{row.get('failure', 0)} | "
                f"{row.get('avg_ms', 0)}ms | {row.get('p50_ms', 0)}ms | {row.get('p95_ms', 0)}ms | "
                f"{row.get('max_ms', 0)}ms | {row.get('retries', 0)} | {row.get('size', 0)}"
            )
        return "\n".join(lines)

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._counters.clear()


_METRICS = PerformanceMetrics()


def performance_metrics() -> PerformanceMetrics:
    return _METRICS

# -*- coding: utf-8 -*-
"""프로젝트에 저장할 API 사용 이벤트 생성."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .api_quota_service import api_quota_service


def begin_usage_snapshot() -> dict[str, dict[str, int]]:
    return api_quota_service().usage_counters()


def finish_usage_snapshot(before: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
    return api_quota_service().counter_delta(before, api_quota_service().usage_counters())


def make_usage_event(
    workflow: str,
    delta: dict[str, dict[str, int]],
    *,
    expected_calls: int = 0,
    mode: str = "",
    detail: str = "",
) -> dict[str, Any]:
    requests = sum(int(row.get("requests", 0)) for row in delta.values())
    cache_hits = sum(int(row.get("cache_hits", 0)) for row in delta.values())
    retries = sum(int(row.get("retries", 0)) for row in delta.values())
    fallbacks = sum(int(row.get("fallbacks", 0)) for row in delta.values())
    blocked = sum(int(row.get("blocked", 0)) for row in delta.values())
    return {
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "workflow": str(workflow),
        "mode": str(mode),
        "expected_calls": max(0, int(expected_calls or 0)),
        "actual_requests": requests,
        "cache_hits": cache_hits,
        "retries": retries,
        "fallbacks": fallbacks,
        "blocked": blocked,
        "providers": delta,
        "detail": str(detail or "")[:1000],
    }


def append_usage_event(state: Any, event: dict[str, Any], *, max_events: int = 500) -> None:
    if not isinstance(event, dict):
        return
    rows = list(getattr(state, "api_usage_log", []) or [])
    rows.append(event)
    state.api_usage_log = rows[-max(10, int(max_events)) :]

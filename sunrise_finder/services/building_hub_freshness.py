# -*- coding: utf-8 -*-
"""건축HUB 응답 완전성, fingerprint, 수동 재조회 후보 판정."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Mapping, Sequence

from .building_hub_cache import BuildingHubOperationCache


FINGERPRINT_ALGORITHM = "sha256-canonical-business-payload-v1"
_COMPLETE_STATES = {"success_with_data", "success_empty"}


def _int_value(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _operation_keys(
    payloads: Sequence[Mapping[str, Any]], requested_operations: Sequence[str] | None,
) -> list[str]:
    if requested_operations is not None:
        return list(dict.fromkeys(str(key).strip() for key in requested_operations if str(key).strip()))
    keys: list[str] = []
    for payload in payloads:
        for key, value in payload.items():
            if not str(key).startswith("_") and isinstance(value, Mapping) and key not in keys:
                keys.append(str(key))
    return keys


def _classify_result(result: Any) -> dict[str, Any]:
    if not isinstance(result, Mapping):
        return {
            "state": "not_completed", "complete": False,
            "item_count": 0, "total_count": 0, "truncated": False,
            "from_cache": False, "cache_age_seconds": 0,
        }

    items = result.get("items")
    item_count = sum(1 for row in (items or []) if isinstance(row, Mapping)) if isinstance(items, list) else 0
    total_count = _int_value(result.get("total_count", item_count), item_count)
    truncated = bool(result.get("truncated"))
    result_code = str(result.get("result_code", "") or "").upper()
    status = str(result.get("status", "") or "")
    if result_code == "FAIL_FAST_SKIPPED" or status == "선행오류중단":
        state = "not_completed"
    elif not bool(result.get("ok")):
        state = "failed"
    elif truncated or total_count > item_count:
        state = "truncated"
    elif total_count < item_count:
        state = "count_mismatch"
    elif item_count == 0 and total_count == 0:
        state = "success_empty"
    else:
        state = "success_with_data"

    return {
        "state": state,
        "complete": state in _COMPLETE_STATES,
        "item_count": item_count,
        "total_count": total_count,
        "truncated": truncated,
        "from_cache": bool(result.get("from_cache")),
        "cache_age_seconds": _int_value(result.get("cache_age_seconds", 0)),
        "status": status,
    }


def build_operation_completeness(
    payloads: Sequence[Mapping[str, Any]],
    requested_operations: Sequence[str] | None = None,
    labels: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """요청 operation별 데이터·0건·실패·미수신 상태를 대지 단위로 집계한다."""
    payload_rows = [row for row in payloads if isinstance(row, Mapping)]
    requested = _operation_keys(payload_rows, requested_operations)
    by_operation: dict[str, dict[str, Any]] = {}
    for key in requested:
        results = [_classify_result(payload.get(key)) for payload in payload_rows]
        if not results:
            results = [_classify_result(None)]
        complete_count = sum(1 for row in results if row["complete"])
        states = [str(row["state"]) for row in results]
        if complete_count == len(results):
            state = "success_empty" if all(value == "success_empty" for value in states) else "success_with_data"
        elif len(results) == 1:
            state = states[0]
        else:
            state = "partial"
        cache_ages = [int(row["cache_age_seconds"]) for row in results if row["from_cache"]]
        by_operation[key] = {
            "label": str((labels or {}).get(key, key)),
            "state": state,
            "complete": complete_count == len(results),
            "item_count": sum(int(row["item_count"]) for row in results),
            "total_count": sum(int(row["total_count"]) for row in results),
            "truncated": any(bool(row["truncated"]) for row in results),
            "parcel_count": len(results),
            "complete_parcel_count": complete_count,
            "failed_parcel_count": sum(1 for row in results if row["state"] == "failed"),
            "not_completed_parcel_count": sum(1 for row in results if row["state"] == "not_completed"),
            "from_cache": bool(cache_ages),
            "cached_parcel_count": len(cache_ages),
            "cache_age_seconds": max(cache_ages or [0]),
        }
    incomplete = [key for key, value in by_operation.items() if not value["complete"]]
    zero_results = [key for key, value in by_operation.items() if value["state"] == "success_empty"]
    failed = [key for key, value in by_operation.items() if value["state"] == "failed"]
    return {
        "schema": "P2_HUB_OPERATION_COMPLETENESS_V1",
        "requested_operations": requested,
        "requested_count": len(requested),
        "complete_count": len(requested) - len(incomplete),
        "incomplete_operations": incomplete,
        "zero_result_operations": zero_results,
        "failed_operations": failed,
        "by_operation": by_operation,
    }


def response_fingerprint(
    payload: Mapping[str, Any], requested_operations: Sequence[str] | None = None,
) -> str:
    """응답 본문만 정규화해 조회시각·캐시 상태와 무관한 SHA-256을 만든다."""
    requested = _operation_keys([payload], requested_operations)
    canonical: dict[str, Any] = {}
    for key in sorted(requested):
        result = payload.get(key)
        classified = _classify_result(result)
        items = result.get("items") if isinstance(result, Mapping) else []
        rows = [
            json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
            for row in (items or []) if isinstance(row, Mapping)
        ]
        canonical[key] = {
            "state": classified["state"],
            "total_count": classified["total_count"],
            "items": sorted(rows),
        }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _parse_timestamp(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone(timezone.utc)


def assess_refresh_candidate(register: Any, now: datetime | None = None) -> dict[str, Any]:
    """오래됐거나 불완전한 HUB 기록을 수동 재조회 후보로 판정한다.

    새 네트워크 호출은 하지 않는다. 상태를 확인해 UI·품질검사에서만 사용한다.
    양성/무자료 만료 기준은 현재 HUB operation cache TTL과 맞춘다.
    """
    try:
        raw = json.loads(str(getattr(register, "hub_raw_data_json", "{}") or "{}"))
    except (TypeError, json.JSONDecodeError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    meta = raw.get("_meta") if isinstance(raw.get("_meta"), dict) else {}
    operation_map = meta.get("operation_completeness")
    if isinstance(operation_map, dict) and isinstance(operation_map.get("by_operation"), dict):
        by_operation = operation_map["by_operation"]
    else:
        requested = meta.get("requested_operations")
        if not isinstance(requested, list):
            requested = [key for key, value in raw.items() if not str(key).startswith("_") and isinstance(value, dict)]
        summary = build_operation_completeness([raw], requested)
        by_operation = summary["by_operation"]
    if not by_operation:
        return {"candidate": False, "reason": "", "incomplete_operations": [], "stale_operations": []}

    incomplete: list[str] = []
    stale: list[str] = []
    now_utc = (now or datetime.now().astimezone()).astimezone(timezone.utc)
    queried_at = _parse_timestamp(meta.get("queried_at") or getattr(register, "queried_at", ""))
    query_age = max(0, int((now_utc - queried_at).total_seconds())) if queried_at else 0
    for key, info in by_operation.items():
        if not isinstance(info, dict):
            incomplete.append(str(key))
            continue
        if not bool(info.get("complete")):
            incomplete.append(str(key))
        item_count = _int_value(info.get("item_count"))
        total_count = _int_value(info.get("total_count"))
        cache_age = _int_value(info.get("cache_age_seconds"))
        age = query_age + cache_age if bool(info.get("from_cache")) else query_age
        ttl = (
            BuildingHubOperationCache.NEGATIVE_TTL
            if item_count == 0 and total_count == 0
            else BuildingHubOperationCache.POSITIVE_TTL
        )
        if age >= ttl:
            stale.append(str(key))

    labels = {
        str(key): str(info.get("label") or key)
        for key, info in by_operation.items() if isinstance(info, dict)
    }
    reasons: list[str] = []
    if incomplete:
        names = ", ".join(labels.get(key, key) for key in incomplete[:5])
        reasons.append(f"불완전 operation: {names}")
    if stale:
        names = ", ".join(labels.get(key, key) for key in stale[:5])
        reasons.append(f"신선도 기준 경과: {names}")
    return {
        "candidate": bool(incomplete or stale),
        "reason": " · ".join(reasons),
        "incomplete_operations": incomplete,
        "stale_operations": stale,
    }

# -*- coding: utf-8 -*-
"""건축HUB 지번·업무별 응답 캐시.

정상 결과는 31일, 정상 무자료 결과는 7일 저장한다. 인증·통신·파싱 실패는
저장하지 않아 오류가 장기간 고착되지 않게 한다.
"""
from __future__ import annotations

from contextlib import contextmanager

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from ..utils.paths import user_cache_dir


class BuildingHubOperationCache:
    CACHE_VERSION = "R4_5_5_PERFORMANCE_RESULT_FIELDS_V6"
    POSITIVE_TTL = 31 * 86400
    NEGATIVE_TTL = 7 * 86400

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path or (user_cache_dir() / "building_hub_operation_cache.sqlite3"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=8.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=8000")
        return conn

    @contextmanager
    def _connection(self):
        """Yield a SQLite connection and always close its Windows file handle."""
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def close(self) -> None:
        """Flush WAL state and release transient SQLite sidecar handles."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                conn.close()

    def _ensure_schema(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS building_hub_cache (
                    cache_key TEXT PRIMARY KEY,
                    operation TEXT NOT NULL,
                    parcel_key TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    is_negative INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_building_hub_cache_expiry
                    ON building_hub_cache(expires_at);
                """
            )
            conn.execute("DELETE FROM building_hub_cache WHERE expires_at<=?", (time.time(),))

    @staticmethod
    def parcel_key(query: Any) -> str:
        return "|".join([
            str(getattr(query, "sigungu_code", "") or ""),
            str(getattr(query, "bjdong_code", "") or ""),
            str(getattr(query, "plat_gb_cd", "0") or "0"),
            str(query.normalized_bun() if hasattr(query, "normalized_bun") else getattr(query, "bun", "")),
            str(query.normalized_ji() if hasattr(query, "normalized_ji") else getattr(query, "ji", "0")),
        ])

    @classmethod
    def make_key(cls, query: Any, operation: str, num_of_rows: int, max_pages: int) -> tuple[str, str]:
        parcel = cls.parcel_key(query)
        raw = f"{cls.CACHE_VERSION}|{parcel}|{operation}|{int(num_of_rows)}|{int(max_pages)}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest(), parcel

    def get(self, query: Any, operation: str, num_of_rows: int, max_pages: int) -> dict[str, Any] | None:
        cache_key, _parcel = self.make_key(query, operation, num_of_rows, max_pages)
        now = time.time()
        try:
            with self._lock, self._connection() as conn:
                row = conn.execute(
                    "SELECT payload_json, created_at, expires_at FROM building_hub_cache WHERE cache_key=?",
                    (cache_key,),
                ).fetchone()
                if not row:
                    return None
                if float(row[2] or 0) <= now:
                    conn.execute("DELETE FROM building_hub_cache WHERE cache_key=?", (cache_key,))
                    conn.commit()
                    return None
                conn.execute(
                    "UPDATE building_hub_cache SET hit_count=hit_count+1, last_hit_at=? WHERE cache_key=?",
                    (now, cache_key),
                )
                conn.commit()
                payload = json.loads(str(row[0] or "{}"))
                if isinstance(payload, dict):
                    created_at = float(row[1] or 0)
                    expires_at = float(row[2] or 0)
                    payload["from_cache"] = True
                    payload["cache_created_at"] = created_at
                    payload["cache_expires_at"] = expires_at
                    payload["cache_age_seconds"] = max(0, int(now - created_at)) if created_at else 0
                    return payload
        except Exception:
            return None
        return None

    def put(self, query: Any, operation: str, num_of_rows: int, max_pages: int, result: dict[str, Any]) -> bool:
        if not isinstance(result, dict) or not bool(result.get("ok")):
            return False
        items = list(result.get("items") or [])
        try:
            total_count = max(0, int(result.get("total_count", len(items)) or 0))
        except (TypeError, ValueError, OverflowError):
            return False
        # Partial pages and contradictory row counts must not become long-lived
        # cache hits. Existing saved results remain visible as manual refresh candidates.
        if bool(result.get("truncated")) or total_count != len(items):
            return False
        negative = not items and int(result.get("total_count", 0) or 0) == 0
        ttl = self.NEGATIVE_TTL if negative else self.POSITIVE_TTL
        cache_key, parcel = self.make_key(query, operation, num_of_rows, max_pages)
        safe_result = dict(result)
        safe_result.pop("from_cache", None)
        # URL·키는 저장하지 않고 업무 결과와 상태만 보존한다.
        safe_result.pop("url", None)
        now = time.time()
        try:
            payload = json.dumps(safe_result, ensure_ascii=False, separators=(",", ":"))
            with self._lock, self._connection() as conn:
                conn.execute(
                    """
                    INSERT INTO building_hub_cache(cache_key, operation, parcel_key, payload_json, is_negative, created_at, expires_at)
                    VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        payload_json=excluded.payload_json, is_negative=excluded.is_negative,
                        created_at=excluded.created_at, expires_at=excluded.expires_at
                    """,
                    (cache_key, str(operation), parcel, payload, 1 if negative else 0, now, now + ttl),
                )
                conn.execute("DELETE FROM building_hub_cache WHERE expires_at<=?", (now,))
                conn.commit()
            return True
        except Exception:
            return False

    def clear(self) -> tuple[bool, str]:
        try:
            with self._lock, self._connection() as conn:
                count = int(conn.execute("SELECT COUNT(*) FROM building_hub_cache").fetchone()[0] or 0)
                conn.execute("DELETE FROM building_hub_cache")
                conn.commit()
            return True, f"건축HUB 캐시 {count:,}건을 삭제했습니다."
        except Exception as exc:
            return False, f"건축HUB 캐시 삭제 실패: {exc}"


_SINGLETON: BuildingHubOperationCache | None = None
_SINGLETON_LOCK = threading.Lock()


def building_hub_operation_cache() -> BuildingHubOperationCache:
    global _SINGLETON
    if _SINGLETON is None:
        with _SINGLETON_LOCK:
            if _SINGLETON is None:
                _SINGLETON = BuildingHubOperationCache()
    return _SINGLETON

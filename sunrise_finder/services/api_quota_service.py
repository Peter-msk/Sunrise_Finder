# -*- coding: utf-8 -*-
"""외부 무료 API의 로컬 사용량·속도·안전 예산 관리.

공급자 대시보드의 실제 사용량을 읽는 기능은 제공되지 않으므로 이 모듈의 수치는
Sunrise Finder 프로세스가 발생시킨 물리 HTTP 요청을 기준으로 한 *로컬 추정치*다.
다른 프로그램이나 다른 PC가 같은 키를 사용하면 공급자 실제 사용량과 차이가 날 수 있다.
"""
from __future__ import annotations

from contextlib import contextmanager

from dataclasses import dataclass
from datetime import datetime, timedelta
import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, Optional

from ..integrations.api_registry import API_QUOTA_POLICIES, ApiQuotaPolicy
from ..utils.paths import user_data_dir


PROFILE_RATIOS = {
    "saving": 0.70,
    "balanced": 0.85,
    "max_efficiency": 0.95,
    "full": 1.00,
}


class ApiQuotaExceeded(RuntimeError):
    """로컬 안전 예산 또는 공급자 제한 신호로 요청이 차단됨."""

    def __init__(self, provider: str, message: str, *, reset_at: str = "") -> None:
        super().__init__(message)
        self.provider = provider
        self.reset_at = reset_at


@dataclass(frozen=True)
class ApiUsageRow:
    provider: str
    daily_limit: int
    daily_used: int
    daily_remaining: int
    monthly_limit: int
    monthly_used: int
    monthly_remaining: int
    cache_hits: int
    retry_count: int
    fallback_count: int
    blocked_count: int
    reserve_ratio: float
    note: str


class ApiQuotaService:
    """SQLite 기반의 스레드 안전 로컬 사용량 계량기."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path or (user_data_dir() / "api_usage.sqlite3"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._rate_lock = threading.RLock()
        self._next_allowed: Dict[str, float] = {}
        self._settings_cache: tuple[float, str] = (0.0, "balanced")
        self._block_cache: Dict[str, tuple[float, float, str]] = {}
        self._pending_usage: Dict[tuple[str, str, str, str], list[int]] = {}
        self._pending_usage_count = 0
        self._pending_usage_last_flush = time.monotonic()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=8.0, isolation_level=None)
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
        """Flush batched counters, WAL state, and transient SQLite handles."""
        self._flush_pending_usage()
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
                CREATE TABLE IF NOT EXISTS api_usage (
                    provider TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    day_key TEXT NOT NULL,
                    month_key TEXT NOT NULL,
                    request_count INTEGER NOT NULL DEFAULT 0,
                    cache_hits INTEGER NOT NULL DEFAULT 0,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    fallback_count INTEGER NOT NULL DEFAULT 0,
                    blocked_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(provider, operation, day_key)
                );
                CREATE INDEX IF NOT EXISTS idx_api_usage_provider_day
                    ON api_usage(provider, day_key);
                CREATE INDEX IF NOT EXISTS idx_api_usage_provider_month
                    ON api_usage(provider, month_key);
                CREATE TABLE IF NOT EXISTS api_blocks (
                    provider TEXT PRIMARY KEY,
                    blocked_until REAL NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                """
            )
            columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(api_usage)")}
            if "retry_count" not in columns:
                conn.execute("ALTER TABLE api_usage ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
            if "fallback_count" not in columns:
                conn.execute("ALTER TABLE api_usage ADD COLUMN fallback_count INTEGER NOT NULL DEFAULT 0")

    @staticmethod
    def _now() -> datetime:
        return datetime.now().astimezone()

    @classmethod
    def _keys(cls) -> tuple[str, str]:
        now = cls._now()
        return now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")

    @staticmethod
    def _reset_at(period: str) -> str:
        now = ApiQuotaService._now()
        if period == "month":
            year, month = now.year, now.month
            if month == 12:
                next_dt = now.replace(year=year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
            else:
                next_dt = now.replace(month=month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            next_dt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return next_dt.isoformat(timespec="seconds")

    def _profile(self) -> str:
        now = time.monotonic()
        cached_at, cached_value = self._settings_cache
        if now - cached_at < 2.0:
            return cached_value
        value = "balanced"
        try:
            from .app_settings_service import AppSettingsService
            value = str(AppSettingsService.load().api_quota_profile or "balanced")
        except Exception:
            pass
        if value not in PROFILE_RATIOS:
            value = "balanced"
        self._settings_cache = (now, value)
        return value

    def reserve_ratio(self) -> float:
        return PROFILE_RATIOS.get(self._profile(), 0.95)

    @staticmethod
    def policy(provider: str) -> ApiQuotaPolicy:
        key = str(provider or "DEFAULT").upper()
        return API_QUOTA_POLICIES.get(key, API_QUOTA_POLICIES["DEFAULT"])

    def _wait_rate(self, provider: str, cancel_callback=None) -> None:
        policy = self.policy(provider)
        qps = float(policy.requests_per_second or 0.0)
        if qps <= 0:
            return
        interval = 1.0 / qps
        key = str(provider or "DEFAULT").upper()
        while True:
            if cancel_callback and cancel_callback():
                raise RuntimeError("사용자중지")
            with self._rate_lock:
                now = time.monotonic()
                ready = self._next_allowed.get(key, 0.0)
                if now >= ready:
                    self._next_allowed[key] = now + interval
                    return
                delay = min(ready - now, 0.2)
            time.sleep(max(0.01, delay))

    def _flush_pending_usage_locked(self) -> None:
        if not self._pending_usage:
            self._pending_usage_last_flush = time.monotonic()
            return
        pending = self._pending_usage
        pending_count = self._pending_usage_count
        self._pending_usage = {}
        self._pending_usage_count = 0
        now_text = self._now().isoformat(timespec="seconds")
        try:
            with self._connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                for (provider, operation, day_key, month_key), values in pending.items():
                    request_count, retry_count = int(values[0]), int(values[1])
                    conn.execute(
                        """
                        INSERT INTO api_usage(provider, operation, day_key, month_key, request_count, cache_hits, retry_count, fallback_count, blocked_count, updated_at)
                        VALUES(?,?,?,?,?,0,?,0,0,?)
                        ON CONFLICT(provider, operation, day_key) DO UPDATE SET
                            request_count=request_count+excluded.request_count,
                            retry_count=retry_count+excluded.retry_count,
                            month_key=excluded.month_key, updated_at=excluded.updated_at
                        """,
                        (provider, operation, day_key, month_key, request_count, retry_count, now_text),
                    )
                conn.execute("COMMIT")
        except Exception:
            for key, values in pending.items():
                current = self._pending_usage.setdefault(key, [0, 0])
                current[0] += int(values[0])
                current[1] += int(values[1])
            self._pending_usage_count += pending_count
            raise
        finally:
            self._pending_usage_last_flush = time.monotonic()

    def _flush_pending_usage(self) -> None:
        try:
            with self._lock:
                self._flush_pending_usage_locked()
        except Exception:
            # 사용량 계량 장애가 실제 지도 표시를 차단하면 안 된다.
            return

    def _queue_usage(self, provider: str, operation: str, *, is_retry: bool = False) -> None:
        day_key, month_key = self._keys()
        key = (provider, operation, day_key, month_key)
        with self._lock:
            row = self._pending_usage.setdefault(key, [0, 0])
            row[0] += 1
            row[1] += 1 if is_retry else 0
            self._pending_usage_count += 1
            elapsed = time.monotonic() - self._pending_usage_last_flush
            if self._pending_usage_count >= 32 or elapsed >= 2.0:
                try:
                    self._flush_pending_usage_locked()
                except Exception:
                    # 계량 데이터는 메모리에 복원되며 다음 flush에서 재시도한다.
                    return

    def _check_block(self, provider: str) -> None:
        key = str(provider or "DEFAULT").upper()
        now_monotonic = time.monotonic()
        cached = self._block_cache.get(key)
        if cached and now_monotonic - cached[0] < 2.0:
            blocked_until, reason = cached[1], cached[2]
        else:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT blocked_until, reason FROM api_blocks WHERE provider=?", (key,)
                ).fetchone()
                if not row:
                    self._block_cache[key] = (now_monotonic, 0.0, "")
                    return
                blocked_until, reason = float(row[0] or 0), str(row[1] or "")
                if blocked_until <= time.time():
                    conn.execute("DELETE FROM api_blocks WHERE provider=?", (key,))
                    blocked_until, reason = 0.0, ""
                self._block_cache[key] = (now_monotonic, blocked_until, reason)
        if blocked_until > time.time():
            reset = datetime.fromtimestamp(blocked_until).astimezone().isoformat(timespec="seconds")
            raise ApiQuotaExceeded(key, f"{key} 요청이 일시 중지되었습니다: {reason}", reset_at=reset)

    def before_request(self, provider: str, operation: str = "", cancel_callback=None, *, is_retry: bool = False) -> None:
        """실제 HTTP 요청 직전에 호출한다. 재시도도 각각 1회로 계량된다."""
        key = str(provider or "DEFAULT").upper()
        operation = str(operation or "default")[:160]
        self._check_block(key)
        self._wait_rate(key, cancel_callback=cancel_callback)
        policy = self.policy(key)
        if key in {"VWORLD_MAP", "VWORLD_WMTS", "VWORLD_WMS"} and operation.lower() in {"wmts", "wms"} and not policy.daily_limit and not policy.monthly_limit:
            self._queue_usage(key, operation, is_retry=is_retry)
            return
        day_key, month_key = self._keys()
        ratio = self.reserve_ratio()
        now_text = self._now().isoformat(timespec="seconds")

        with self._lock, self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                daily_used = int(conn.execute(
                    "SELECT COALESCE(SUM(request_count),0) FROM api_usage WHERE provider=? AND day_key=?",
                    (key, day_key),
                ).fetchone()[0] or 0)
                monthly_used = int(conn.execute(
                    "SELECT COALESCE(SUM(request_count),0) FROM api_usage WHERE provider=? AND month_key=?",
                    (key, month_key),
                ).fetchone()[0] or 0)
                daily_budget = int(policy.daily_limit * ratio) if policy.daily_limit else 0
                monthly_budget = int(policy.monthly_limit * ratio) if policy.monthly_limit else 0
                if daily_budget and daily_used + 1 > daily_budget:
                    self._increment_blocked(conn, key, operation, day_key, month_key, now_text)
                    conn.execute("COMMIT")
                    raise ApiQuotaExceeded(
                        key,
                        f"{key} 일일 안전예산 {daily_budget:,}회를 모두 사용했습니다. "
                        "캐시 결과 또는 다음 초기화 이후 조회를 사용하세요.",
                        reset_at=self._reset_at("day"),
                    )
                if monthly_budget and monthly_used + 1 > monthly_budget:
                    self._increment_blocked(conn, key, operation, day_key, month_key, now_text)
                    conn.execute("COMMIT")
                    raise ApiQuotaExceeded(
                        key,
                        f"{key} 월간 안전예산 {monthly_budget:,}회를 모두 사용했습니다.",
                        reset_at=self._reset_at("month"),
                    )
                conn.execute(
                    """
                    INSERT INTO api_usage(provider, operation, day_key, month_key, request_count, cache_hits, retry_count, fallback_count, blocked_count, updated_at)
                    VALUES(?,?,?,?,1,0,?,0,0,?)
                    ON CONFLICT(provider, operation, day_key) DO UPDATE SET
                        request_count=request_count+1,
                        retry_count=retry_count+excluded.retry_count,
                        month_key=excluded.month_key, updated_at=excluded.updated_at
                    """,
                    (key, operation, day_key, month_key, 1 if is_retry else 0, now_text),
                )
                conn.execute("COMMIT")
            except ApiQuotaExceeded:
                raise
            except Exception:
                conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _increment_blocked(conn: sqlite3.Connection, provider: str, operation: str, day_key: str, month_key: str, now_text: str) -> None:
        conn.execute(
            """
            INSERT INTO api_usage(provider, operation, day_key, month_key, request_count, cache_hits, retry_count, fallback_count, blocked_count, updated_at)
            VALUES(?,?,?,?,0,0,0,0,1,?)
            ON CONFLICT(provider, operation, day_key) DO UPDATE SET
                blocked_count=blocked_count+1, updated_at=excluded.updated_at
            """,
            (provider, operation, day_key, month_key, now_text),
        )

    def record_cache_hit(self, provider: str, operation: str = "") -> None:
        key = str(provider or "DEFAULT").upper()
        operation = str(operation or "default")[:160]
        day_key, month_key = self._keys()
        now_text = self._now().isoformat(timespec="seconds")
        try:
            with self._lock, self._connection() as conn:
                conn.execute(
                    """
                    INSERT INTO api_usage(provider, operation, day_key, month_key, request_count, cache_hits, retry_count, fallback_count, blocked_count, updated_at)
                    VALUES(?,?,?,?,0,1,0,0,0,?)
                    ON CONFLICT(provider, operation, day_key) DO UPDATE SET
                        cache_hits=cache_hits+1, updated_at=excluded.updated_at
                    """,
                    (key, operation, day_key, month_key, now_text),
                )
        except Exception:
            pass

    def record_fallback(self, provider: str, operation: str = "route_fallback") -> None:
        key = str(provider or "DEFAULT").upper()
        operation = str(operation or "route_fallback")[:160]
        day_key, month_key = self._keys()
        now_text = self._now().isoformat(timespec="seconds")
        try:
            with self._lock, self._connection() as conn:
                conn.execute(
                    """
                    INSERT INTO api_usage(provider, operation, day_key, month_key, request_count, cache_hits, retry_count, fallback_count, blocked_count, updated_at)
                    VALUES(?,?,?,?,0,0,0,1,0,?)
                    ON CONFLICT(provider, operation, day_key) DO UPDATE SET
                        fallback_count=fallback_count+1, updated_at=excluded.updated_at
                    """,
                    (key, operation, day_key, month_key, now_text),
                )
        except Exception:
            pass

    def usage_counters(self) -> Dict[str, Dict[str, int]]:
        """오늘 기준 실제 요청·캐시·재시도·대체공급자 카운터."""
        self._flush_pending_usage()
        day_key, _month_key = self._keys()
        out: Dict[str, Dict[str, int]] = {}
        try:
            with self._connection() as conn:
                rows = conn.execute(
                    """SELECT provider,
                              COALESCE(SUM(request_count),0), COALESCE(SUM(cache_hits),0),
                              COALESCE(SUM(retry_count),0), COALESCE(SUM(fallback_count),0),
                              COALESCE(SUM(blocked_count),0)
                       FROM api_usage WHERE day_key=? GROUP BY provider""",
                    (day_key,),
                ).fetchall()
            for provider, requests, cache_hits, retries, fallbacks, blocked in rows:
                out[str(provider)] = {
                    "requests": int(requests or 0), "cache_hits": int(cache_hits or 0),
                    "retries": int(retries or 0), "fallbacks": int(fallbacks or 0),
                    "blocked": int(blocked or 0),
                }
        except Exception:
            return {}
        return out

    @staticmethod
    def counter_delta(before: Dict[str, Dict[str, int]], after: Dict[str, Dict[str, int]]) -> Dict[str, Dict[str, int]]:
        providers = set(before) | set(after)
        keys = ("requests", "cache_hits", "retries", "fallbacks", "blocked")
        return {
            provider: {key: max(0, int(after.get(provider, {}).get(key, 0)) - int(before.get(provider, {}).get(key, 0))) for key in keys}
            for provider in providers
            if any(int(after.get(provider, {}).get(key, 0)) - int(before.get(provider, {}).get(key, 0)) for key in keys)
        }

    def mark_throttled(self, provider: str, *, retry_after_seconds: float = 60.0, reason: str = "공급자 속도 제한") -> None:
        key = str(provider or "DEFAULT").upper()
        until = time.time() + max(5.0, min(float(retry_after_seconds or 60.0), 3600.0))
        self._block_cache[key] = (time.monotonic(), until, str(reason or "")[:300])
        now_text = self._now().isoformat(timespec="seconds")
        try:
            with self._connection() as conn:
                conn.execute(
                    """
                    INSERT INTO api_blocks(provider, blocked_until, reason, updated_at) VALUES(?,?,?,?)
                    ON CONFLICT(provider) DO UPDATE SET blocked_until=excluded.blocked_until, reason=excluded.reason, updated_at=excluded.updated_at
                    """,
                    (key, until, str(reason or "")[:300], now_text),
                )
        except Exception:
            pass

    def snapshot(self) -> Dict[str, ApiUsageRow]:
        self._flush_pending_usage()
        day_key, month_key = self._keys()
        ratio = self.reserve_ratio()
        rows: Dict[str, ApiUsageRow] = {}
        with self._connection() as conn:
            for provider, policy in API_QUOTA_POLICIES.items():
                if provider == "DEFAULT":
                    continue
                daily_used = int(conn.execute(
                    "SELECT COALESCE(SUM(request_count),0) FROM api_usage WHERE provider=? AND day_key=?",
                    (provider, day_key),
                ).fetchone()[0] or 0)
                monthly_used = int(conn.execute(
                    "SELECT COALESCE(SUM(request_count),0) FROM api_usage WHERE provider=? AND month_key=?",
                    (provider, month_key),
                ).fetchone()[0] or 0)
                cache_hits = int(conn.execute(
                    "SELECT COALESCE(SUM(cache_hits),0) FROM api_usage WHERE provider=? AND month_key=?",
                    (provider, month_key),
                ).fetchone()[0] or 0)
                retry_count = int(conn.execute(
                    "SELECT COALESCE(SUM(retry_count),0) FROM api_usage WHERE provider=? AND month_key=?",
                    (provider, month_key),
                ).fetchone()[0] or 0)
                fallback_count = int(conn.execute(
                    "SELECT COALESCE(SUM(fallback_count),0) FROM api_usage WHERE provider=? AND month_key=?",
                    (provider, month_key),
                ).fetchone()[0] or 0)
                blocked = int(conn.execute(
                    "SELECT COALESCE(SUM(blocked_count),0) FROM api_usage WHERE provider=? AND month_key=?",
                    (provider, month_key),
                ).fetchone()[0] or 0)
                daily_budget = int(policy.daily_limit * ratio) if policy.daily_limit else 0
                monthly_budget = int(policy.monthly_limit * ratio) if policy.monthly_limit else 0
                rows[provider] = ApiUsageRow(
                    provider=provider,
                    daily_limit=daily_budget,
                    daily_used=daily_used,
                    daily_remaining=max(0, daily_budget - daily_used) if daily_budget else -1,
                    monthly_limit=monthly_budget,
                    monthly_used=monthly_used,
                    monthly_remaining=max(0, monthly_budget - monthly_used) if monthly_budget else -1,
                    cache_hits=cache_hits,
                    retry_count=retry_count,
                    fallback_count=fallback_count,
                    blocked_count=blocked,
                    reserve_ratio=ratio,
                    note=policy.note,
                )
        return rows

    def to_text(self) -> str:
        lines = [
            "Sunrise Finder API 로컬 사용량 추정",
            "=" * 46,
            f"profile={self._profile()}, reserve_ratio={self.reserve_ratio():.0%}",
            "주의: 같은 키를 다른 PC/프로그램에서 사용한 양은 포함되지 않습니다.",
            "",
        ]
        for key, row in self.snapshot().items():
            daily = "제한 미설정" if row.daily_limit <= 0 else f"{row.daily_used:,}/{row.daily_limit:,} (남음 {row.daily_remaining:,})"
            monthly = "제한 미설정" if row.monthly_limit <= 0 else f"{row.monthly_used:,}/{row.monthly_limit:,} (남음 {row.monthly_remaining:,})"
            lines.append(f"[{key}] 일 {daily} | 월 {monthly} | 캐시절감 {row.cache_hits:,} | 재시도 {row.retry_count:,} | 대체 {row.fallback_count:,} | 차단 {row.blocked_count:,}")
            if row.note:
                lines.append(f"  {row.note}")
        return "\n".join(lines) + "\n"


_SINGLETON: Optional[ApiQuotaService] = None
_SINGLETON_LOCK = threading.Lock()


def api_quota_service() -> ApiQuotaService:
    global _SINGLETON
    if _SINGLETON is None:
        with _SINGLETON_LOCK:
            if _SINGLETON is None:
                _SINGLETON = ApiQuotaService()
    return _SINGLETON

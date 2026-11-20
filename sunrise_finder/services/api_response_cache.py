# -*- coding: utf-8 -*-
"""API 응답의 비밀값 비포함 SQLite 캐시."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import zlib

from ..utils.paths import user_cache_dir

_SECRET_NAMES = {
    "key", "servicekey", "confmkey", "appkey", "authorization", "api_key",
    "apikey", "token", "access_token", "client_secret", "password",
}


def _safe_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(k): "[SECRET]" if str(k).lower() in _SECRET_NAMES else _safe_value(v)
            for k, v in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_safe_value(x) for x in value]
    if isinstance(value, bytes):
        return {"bytes_sha256": hashlib.sha256(value).hexdigest(), "size": len(value)}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _safe_url(url: str) -> str:
    parts = urlsplit(str(url or ""))
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        query.append((key, "[SECRET]" if key.lower() in _SECRET_NAMES else value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def make_request_cache_key(
    method: str,
    provider: str,
    url: str,
    *,
    params: Optional[Mapping[str, Any]] = None,
    data: Any = None,
    json_body: Any = None,
) -> str:
    payload = {
        "method": str(method or "GET").upper(),
        "provider": str(provider or "DEFAULT").upper(),
        "url": _safe_url(url),
        "params": _safe_value(params or {}),
        "data": _safe_value(data),
        "json": _safe_value(json_body),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass
class CachedHttpResponse:
    status_code: int
    headers: Dict[str, str]
    content: bytes
    url: str
    from_cache: bool = True

    @property
    def ok(self) -> bool:
        return 200 <= int(self.status_code) < 400

    @property
    def text(self) -> str:
        encoding = "utf-8"
        content_type = str(self.headers.get("Content-Type", "") or "")
        if "charset=" in content_type.lower():
            try:
                encoding = content_type.lower().split("charset=", 1)[1].split(";", 1)[0].strip()
            except Exception:
                pass
        try:
            return self.content.decode(encoding, errors="replace")
        except Exception:
            return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)

    def close(self) -> None:
        return None


class ApiResponseCache:
    MAX_BODY_BYTES = 8 * 1024 * 1024

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path or (user_cache_dir() / "api_response_cache.sqlite3"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=8.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=8000")
        return conn

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS api_response_cache (
                    cache_key TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    content_type TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    content_blob BLOB NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_api_response_cache_expiry
                    ON api_response_cache(expires_at);
                """
            )
            conn.execute("DELETE FROM api_response_cache WHERE expires_at<=?", (time.time(),))

    def get(self, cache_key: str) -> Optional[CachedHttpResponse]:
        now = time.time()
        try:
            with self._lock, self._connect() as conn:
                row = conn.execute(
                    "SELECT status_code, content_type, url, content_blob, expires_at FROM api_response_cache WHERE cache_key=?",
                    (cache_key,),
                ).fetchone()
                if not row:
                    return None
                if float(row[4] or 0) <= now:
                    conn.execute("DELETE FROM api_response_cache WHERE cache_key=?", (cache_key,))
                    conn.commit()
                    return None
                conn.execute(
                    "UPDATE api_response_cache SET hit_count=hit_count+1, last_hit_at=? WHERE cache_key=?",
                    (now, cache_key),
                )
                conn.commit()
                content = zlib.decompress(bytes(row[3]))
                return CachedHttpResponse(
                    status_code=int(row[0]),
                    headers={"Content-Type": str(row[1] or "")},
                    content=content,
                    url=str(row[2] or ""),
                )
        except Exception:
            return None

    def put(self, cache_key: str, provider: str, response: Any, ttl_seconds: int) -> bool:
        if ttl_seconds <= 0:
            return False
        try:
            status_code = int(getattr(response, "status_code", 0) or 0)
            if status_code != 200:
                return False
            content = bytes(getattr(response, "content", b"") or b"")
            if not content or len(content) > self.MAX_BODY_BYTES:
                return False
            headers = getattr(response, "headers", {}) or {}
            content_type = str(headers.get("Content-Type", "") or "")[:300]
            url = str(getattr(response, "url", "") or "")[:1200]
            now = time.time()
            blob = sqlite3.Binary(zlib.compress(content, level=6))
            with self._lock, self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO api_response_cache(cache_key, provider, status_code, content_type, url, content_blob, created_at, expires_at, hit_count, last_hit_at)
                    VALUES(?,?,?,?,?,?,?,?,0,0)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        provider=excluded.provider, status_code=excluded.status_code,
                        content_type=excluded.content_type, url=excluded.url,
                        content_blob=excluded.content_blob, created_at=excluded.created_at,
                        expires_at=excluded.expires_at
                    """,
                    (cache_key, str(provider or "DEFAULT").upper(), status_code, content_type, url, blob, now, now + int(ttl_seconds)),
                )
                conn.execute("DELETE FROM api_response_cache WHERE expires_at<=?", (now,))
                conn.execute(
                    """DELETE FROM api_response_cache WHERE cache_key IN (
                        SELECT cache_key FROM api_response_cache
                        ORDER BY COALESCE(last_hit_at,0) DESC, created_at DESC
                        LIMIT -1 OFFSET 20000
                    )"""
                )
                conn.commit()
            return True
        except Exception:
            return False

    def clear(self) -> tuple[bool, str]:
        try:
            with self._lock, self._connect() as conn:
                count = int(conn.execute("SELECT COUNT(*) FROM api_response_cache").fetchone()[0] or 0)
                conn.execute("DELETE FROM api_response_cache")
                conn.commit()
            return True, f"API 응답 캐시 {count:,}건을 삭제했습니다."
        except Exception as exc:
            return False, f"API 응답 캐시 삭제 실패: {exc}"

    def stats(self) -> Dict[str, int]:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(hit_count),0), COALESCE(SUM(LENGTH(content_blob)),0) FROM api_response_cache WHERE expires_at>?",
                    (time.time(),),
                ).fetchone()
                return {"entries": int(row[0] or 0), "hits": int(row[1] or 0), "compressed_bytes": int(row[2] or 0)}
        except Exception:
            return {"entries": 0, "hits": 0, "compressed_bytes": 0}


_SINGLETON: Optional[ApiResponseCache] = None
_SINGLETON_LOCK = threading.Lock()


def api_response_cache() -> ApiResponseCache:
    global _SINGLETON
    if _SINGLETON is None:
        with _SINGLETON_LOCK:
            if _SINGLETON is None:
                _SINGLETON = ApiResponseCache()
    return _SINGLETON

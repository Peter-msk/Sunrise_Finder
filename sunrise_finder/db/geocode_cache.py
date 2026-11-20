# -*- coding: utf-8 -*-
"""주소→좌표 검색 결과 영속 캐시.

기존 AddressSearchService.cache는 프로세스 메모리에만 존재해 프로그램을
재시작하면 사라진다. 대량 현장조사 배치(수백~수천 건)를 여러 세션에 걸쳐
반복 처리하는 실무 특성상, 이미 성공적으로 확정된 주소를 재실행 시 VWorld/
JUSO/Kakao/TMAP에 다시 호출하는 것은 불필요한 API 쿼터 소모와 지연을
유발한다. 이 모듈은 SQLite에 "성공" 상태 결과만 write-through로 저장하고,
다음 실행에서 우선 조회한다.

실패해도 검색 흐름 자체를 막지 않도록 모든 메서드는 예외를 흡수한다.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar

T = TypeVar("T")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS geocode_cache (
    cache_key TEXT PRIMARY KEY,
    result_json TEXT NOT NULL,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    provider_candidates_json TEXT NOT NULL DEFAULT '[]',
    status TEXT,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_geocode_cache_status ON geocode_cache(status);
"""


def _dataclass_from_dict(cls: Type[T], data: Dict[str, Any]) -> T:
    allowed = {f.name for f in fields(cls)}
    kwargs = {k: v for k, v in (data or {}).items() if k in allowed}
    return cls(**kwargs)  # type: ignore[arg-type]


class GeocodeCacheStore:
    """스레드 세이프한 SQLite 기반 주소 검색 결과 캐시.

    동일 DB 경로를 여러 AddressSearchService/Worker가 공유해도 쓰기 충돌이
    발생하지 않도록 경로별 프로세스 공용 잠금을 사용한다.
    """

    _registry_guard = threading.Lock()
    _path_locks: Dict[str, threading.RLock] = {}

    @classmethod
    def _lock_for_path(cls, path: Path) -> threading.RLock:
        key = str(Path(path).resolve()).lower()
        with cls._registry_guard:
            lock = cls._path_locks.get(key)
            if lock is None:
                lock = threading.RLock()
                cls._path_locks[key] = lock
            return lock

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._lock = self._lock_for_path(self.db_path)
        self._enabled = True
        self._conn: Optional[sqlite3.Connection] = None
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = self._open()
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        except Exception:
            # 캐시 DB를 만들 수 없어도(권한/디스크 문제 등) 프로그램은 계속 동작해야 한다.
            self._enabled = False
            self._conn = None

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _connect(self) -> sqlite3.Connection:
        """호출마다 새 연결을 열지 않고 인스턴스 생명주기 동안 하나의 연결을 재사용한다.

        배치 처리에서 주소 1건마다 매번 새 SQLite 연결을 여닫으면(WAL 설정 포함)
        수백~수천 건 누적 시 그 자체가 지연 요인이 된다. AddressSearchService는
        단일 스레드(단건검색 UI 스레드 또는 배치 워커 스레드) 안에서만 쓰이므로
        연결 재사용이 안전하다.
        """
        if self._conn is None:
            self._conn = self._open()
        return self._conn

    def __del__(self) -> None:
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:
            pass

    @property
    def enabled(self) -> bool:
        return self._enabled

    def get(self, key: str, result_cls: Type[T], candidate_cls: type, provider_candidate_cls: type) -> Optional[Dict[str, Any]]:
        if not self._enabled:
            return None
        try:
            with self._lock, self._connect() as conn:
                row = conn.execute(
                    "SELECT result_json, candidates_json, provider_candidates_json FROM geocode_cache WHERE cache_key = ?",
                    (key,),
                ).fetchone()
            if not row:
                return None
            result_json, candidates_json, provider_candidates_json = row
            result = _dataclass_from_dict(result_cls, json.loads(result_json))
            candidates = [_dataclass_from_dict(candidate_cls, x) for x in json.loads(candidates_json or "[]")]
            provider_candidates = [_dataclass_from_dict(provider_candidate_cls, x) for x in json.loads(provider_candidates_json or "[]")]
            return {"result": result, "candidates": candidates, "provider_candidates": provider_candidates}
        except Exception:
            return None

    def set(self, key: str, result: Any, candidates: List[Any], provider_candidates: List[Any]) -> None:
        if not self._enabled:
            return
        try:
            payload = (
                key,
                json.dumps(asdict(result), ensure_ascii=False),
                json.dumps([asdict(c) for c in candidates], ensure_ascii=False),
                json.dumps([asdict(c) for c in provider_candidates], ensure_ascii=False),
                str(getattr(result, "status", "") or ""),
            )
            with self._lock, self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO geocode_cache (cache_key, result_json, candidates_json, provider_candidates_json, status, updated_at)
                    VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        result_json = excluded.result_json,
                        candidates_json = excluded.candidates_json,
                        provider_candidates_json = excluded.provider_candidates_json,
                        status = excluded.status,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    payload,
                )
                conn.commit()
        except Exception:
            pass

    def stats(self) -> Dict[str, int]:
        if not self._enabled:
            return {"total": 0}
        try:
            with self._lock, self._connect() as conn:
                total = conn.execute("SELECT COUNT(*) FROM geocode_cache").fetchone()[0]
            return {"total": int(total)}
        except Exception:
            return {"total": 0}

    def clear(self) -> None:
        if not self._enabled:
            return
        try:
            with self._lock, self._connect() as conn:
                conn.execute("DELETE FROM geocode_cache")
                conn.commit()
        except Exception:
            pass


def default_cache_path():
    from ..utils.paths import app_base_dir
    return app_base_dir() / "cache" / "geocode_cache.sqlite3"


def clear_default_cache() -> tuple[bool, str]:
    """설정 탭 등 UI에서 호출하는 캐시 비우기 헬퍼.

    영속 캐시는 만료 시점이 없어서(성공 결과는 영구 보관), 법정동 개편·주소
    재정비 등으로 실제 값이 바뀐 뒤에도 예전 결과를 계속 재사용할 수 있다.
    사용자가 필요할 때 명시적으로 비울 수 있는 경로를 열어둔다.
    """
    try:
        store = GeocodeCacheStore(default_cache_path())
        before = store.stats().get("total", 0)
        store.clear()
        return True, f"주소검색 캐시 {before}건을 비웠습니다."
    except Exception as exc:
        return False, f"캐시 비우기 실패: {exc}"

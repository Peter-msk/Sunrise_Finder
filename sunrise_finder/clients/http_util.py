# -*- coding: utf-8 -*-
"""외부 API 공통 연결 풀·재시도·회로차단·쿼터·응답캐시 래퍼."""
from __future__ import annotations
from ..constants import APP_VERSION

from email.utils import parsedate_to_datetime
import random
import threading
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

try:
    import requests
    from requests.adapters import HTTPAdapter
except Exception:  # pragma: no cover
    requests = None
    HTTPAdapter = None

from ..constants import (
    HTTP_BACKOFF_BASE_SECONDS,
    HTTP_MAX_RETRIES,
    HTTP_RETRY_STATUS_CODES,
    REQUEST_TIMEOUT,
)
from ..services.api_quota_service import ApiQuotaExceeded, api_quota_service
from ..services.api_response_cache import CachedHttpResponse, api_response_cache, make_request_cache_key
from ..services.performance_metrics import performance_metrics


TimeoutValue = float | int | Tuple[float, float]


class HostCircuitOpen(RuntimeError):
    """동일 호스트의 반복 연결 실패로 잠시 요청을 차단한 상태."""


class _SessionPool:
    """스레드마다 requests.Session을 하나 유지해 TCP/TLS 연결을 재사용한다."""

    def __init__(self) -> None:
        self._local = threading.local()

    def get(self):
        if requests is None:
            raise RuntimeError("requests 패키지가 없습니다.")
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=0, pool_block=True)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
            session.headers.update({"User-Agent": f"SunriseFinder/{APP_VERSION} (+Windows desktop)"})
            self._local.session = session
        return session

    def close_current(self) -> None:
        session = getattr(self._local, "session", None)
        if session is not None:
            try:
                session.close()
            finally:
                self._local.session = None


class _CircuitBreaker:
    def __init__(self, threshold: int = 3, cooldown_seconds: float = 30.0) -> None:
        self.threshold = max(2, int(threshold))
        self.cooldown_seconds = max(5.0, float(cooldown_seconds))
        self._lock = threading.RLock()
        self._state: Dict[str, tuple[int, float]] = {}

    def before_request(self, host: str) -> None:
        if not host:
            return
        with self._lock:
            failures, open_until = self._state.get(host, (0, 0.0))
            now = time.monotonic()
            if open_until > now:
                remaining = max(0.0, open_until - now)
                raise HostCircuitOpen(f"{host} 연결 회로가 {remaining:.1f}초 동안 일시 중지되었습니다.")
            if open_until and open_until <= now:
                self._state[host] = (0, 0.0)

    def success(self, host: str) -> None:
        if host:
            with self._lock:
                self._state.pop(host, None)

    def failure(self, host: str) -> None:
        if not host:
            return
        with self._lock:
            failures, _open_until = self._state.get(host, (0, 0.0))
            failures += 1
            if failures >= self.threshold:
                self._state[host] = (failures, time.monotonic() + self.cooldown_seconds)
            else:
                self._state[host] = (failures, 0.0)

    def snapshot(self) -> Dict[str, Dict[str, float]]:
        now = time.monotonic()
        with self._lock:
            return {
                host: {"failures": float(failures), "remaining_seconds": max(0.0, until - now)}
                for host, (failures, until) in self._state.items()
            }


class _ProviderGate:
    """공급자별 동시 요청 수를 제한해 중첩 Worker의 연결 폭주를 막는다."""

    DEFAULT_LIMITS = {
        "JUSO": 2,
        "VWORLD": 3,
        "VWORLD_MAP": 8,
        "VWORLD_WMTS": 8,
        "VWORLD_WMS": 6,
        "VWORLD_WFS": 4,
        "KAKAO": 4,
        "KAKAO_ROUTE": 3,
        "NAVER_ROUTE": 2,
        "TMAP_POI": 3,
        "TMAP_GEOCODE": 3,
        "TMAP_ROUTE": 2,
        "PUBLIC_DATA": 2,
        "BUILDING_HUB": 2,
        "DEFAULT": 4,
    }

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._semaphores: Dict[str, threading.BoundedSemaphore] = {}

    def _semaphore(self, provider: str) -> threading.BoundedSemaphore:
        key = str(provider or "DEFAULT").upper()
        with self._lock:
            sem = self._semaphores.get(key)
            if sem is None:
                sem = threading.BoundedSemaphore(self.DEFAULT_LIMITS.get(key, self.DEFAULT_LIMITS["DEFAULT"]))
                self._semaphores[key] = sem
            return sem

    def acquire(self, provider: str, cancel_callback=None, poll_seconds: float = 0.1):
        sem = self._semaphore(provider)
        started = time.perf_counter()
        while True:
            if cancel_callback and cancel_callback():
                raise RuntimeError("사용자중지")
            if sem.acquire(timeout=max(0.02, float(poll_seconds))):
                return sem, (time.perf_counter() - started) * 1000.0


class _TransientResponseCache:
    """저장 금지 공급자도 같은 프로세스의 연속 중복 호출만 수초간 병합한다.

    디스크에 기록하지 않으며 프로세스 종료 시 사라진다. 사용자 배치의 같은 요청이
    거의 동시에 재발행되는 경우만 흡수해 외부 API 호출량을 줄인다.
    """

    TTL_SECONDS = 3.0
    MAX_ENTRIES = 256

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: Dict[str, tuple[float, CachedHttpResponse]] = {}

    @staticmethod
    def _clone(item: CachedHttpResponse) -> CachedHttpResponse:
        return CachedHttpResponse(
            status_code=int(item.status_code), headers=dict(item.headers),
            content=bytes(item.content), url=str(item.url), from_cache=True,
        )

    def get(self, key: str) -> CachedHttpResponse | None:
        now = time.monotonic()
        with self._lock:
            row = self._items.get(key)
            if not row:
                return None
            expires_at, item = row
            if expires_at <= now:
                self._items.pop(key, None)
                return None
            return self._clone(item)

    def put(self, key: str, response: Any) -> None:
        try:
            if int(getattr(response, "status_code", 0) or 0) != 200:
                return
            content = bytes(getattr(response, "content", b"") or b"")
            if not content or len(content) > 8 * 1024 * 1024:
                return
            headers = dict(getattr(response, "headers", {}) or {})
            item = CachedHttpResponse(
                status_code=200, headers={str(k): str(v) for k, v in headers.items()},
                content=content, url=str(getattr(response, "url", "") or ""),
            )
            now = time.monotonic()
            with self._lock:
                if len(self._items) >= self.MAX_ENTRIES:
                    stale = sorted(self._items.items(), key=lambda pair: pair[1][0])[: max(1, self.MAX_ENTRIES // 4)]
                    for old_key, _ in stale:
                        self._items.pop(old_key, None)
                self._items[key] = (now + self.TTL_SECONDS, item)
        except Exception:
            return


class _SingleFlight:
    """동일 요청이 동시에 들어오면 첫 요청의 캐시 저장을 기다린다."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._events: Dict[str, threading.Event] = {}

    def claim(self, key: str) -> tuple[bool, threading.Event]:
        with self._lock:
            event = self._events.get(key)
            if event is None:
                event = threading.Event()
                self._events[key] = event
                return True, event
            return False, event

    def release(self, key: str) -> None:
        with self._lock:
            event = self._events.pop(key, None)
        if event is not None:
            event.set()


_PROVIDER_TIMEOUTS: Dict[str, Tuple[float, float]] = {
    "JUSO": (2.5, 6.0),
    "VWORLD": (3.0, 8.0),
    "VWORLD_MAP": (2.5, 10.0),
    "VWORLD_WMTS": (2.0, 10.0),
    "VWORLD_WMS": (2.5, 15.0),
    "VWORLD_WFS": (3.0, 25.0),
    "KAKAO": (2.5, 6.0),
    "KAKAO_ROUTE": (3.0, 15.0),
    "NAVER_ROUTE": (3.0, 15.0),
    "TMAP_POI": (3.0, 7.0),
    "TMAP_GEOCODE": (3.0, 8.0),
    "TMAP_ROUTE": (3.0, 15.0),
    "PUBLIC_DATA": (3.0, 8.0),
    "BUILDING_HUB": (4.0, 15.0),
}


def timeout_for_provider(provider: str, override: TimeoutValue | None = None) -> TimeoutValue:
    if isinstance(override, tuple):
        return override
    key = str(provider or "").upper()
    if override is None or float(override) == float(REQUEST_TIMEOUT):
        return _PROVIDER_TIMEOUTS.get(key, (3.0, float(REQUEST_TIMEOUT)))
    value = max(1.0, float(override))
    return (min(3.0, value), value)


_SESSION_POOL = _SessionPool()
_CIRCUIT = _CircuitBreaker()
_PROVIDER_GATE = _ProviderGate()
_SINGLE_FLIGHT = _SingleFlight()
_TRANSIENT_CACHE = _TransientResponseCache()


def close_thread_session() -> None:
    _SESSION_POOL.close_current()


def circuit_snapshot() -> Dict[str, Dict[str, float]]:
    return _CIRCUIT.snapshot()


def _retry_after_seconds(response) -> float | None:
    raw = str(response.headers.get("Retry-After", "") or "").strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except Exception:
        pass
    try:
        when = parsedate_to_datetime(raw)
        return max(0.0, when.timestamp() - time.time())
    except Exception:
        return None


def _sleep_backoff(attempt: int, response=None) -> None:
    retry_after = _retry_after_seconds(response) if response is not None else None
    if retry_after is not None:
        delay = min(60.0, retry_after)
    else:
        base = HTTP_BACKOFF_BASE_SECONDS * (2 ** max(0, int(attempt)))
        delay = min(30.0, base + random.uniform(0.0, max(0.05, base * 0.2)))
    time.sleep(delay)


def _cache_enabled_from_settings() -> bool:
    try:
        from ..services.app_settings_service import AppSettingsService
        return bool(AppSettingsService.load().api_response_cache_enabled)
    except Exception:
        return True


def request_with_retry(
    method: str,
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    data: Any = None,
    json: Any = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: TimeoutValue = REQUEST_TIMEOUT,
    max_retries: int = HTTP_MAX_RETRIES,
    session=None,
    cancel_callback=None,
    provider: str = "",
    operation: str = "",
    use_cache: bool | None = None,
    cache_ttl_seconds: int | None = None,
):
    """실제 요청 수를 계량하고 캐시·중복병합 후 필요한 요청만 전송한다.

    캐시 적중은 공급자 호출량을 사용하지 않는다. 실제 네트워크 재시도는 공급자 입장에서
    별도 호출이므로 매 시도마다 사용량을 1회 예약한다. 429는 Retry-After 동안 공급자를
    일시 차단해 연쇄 재시도를 막는다.
    """
    if requests is None:
        raise RuntimeError("requests 패키지가 없습니다.")

    parsed = urlparse(str(url or ""))
    host = parsed.hostname or "unknown"
    provider_key = str(provider or host or "DEFAULT").upper()
    operation_key = str(operation or parsed.path or "default")[:160]
    policy = api_quota_service().policy(provider_key)
    ttl = int(policy.cache_ttl_seconds if cache_ttl_seconds is None else cache_ttl_seconds)
    method_cacheable = str(method).upper() in {"GET", "POST"}
    cache_feature_enabled = _cache_enabled_from_settings() if use_cache is None else bool(use_cache)
    transient_allowed = bool(cache_feature_enabled and method_cacheable)
    cache_allowed = bool(transient_allowed and ttl > 0)
    cache_key = make_request_cache_key(
        method, provider_key, url, params=params, data=data, json_body=json
    ) if transient_allowed else ""
    owner = False

    def _cached_response() -> tuple[CachedHttpResponse | None, str]:
        if not cache_key:
            return None, ""
        transient = _TRANSIENT_CACHE.get(cache_key)
        if transient is not None:
            return transient, "MEMORY_HIT"
        if cache_allowed:
            persisted = api_response_cache().get(cache_key)
            if persisted is not None:
                return persisted, "CACHE_HIT"
        return None, ""

    cached, cache_status = _cached_response()
    if cached is not None:
        api_quota_service().record_cache_hit(provider_key, operation_key)
        performance_metrics().record(
            "http_cache", provider_key, 0.0, ok=True,
            status=cache_status,
            retries=0, size=len(cached.content), gate_wait_ms=0.0,
        )
        return cached

    # 디스크 저장이 금지된 공급자도 동일 프로세스에서 동시에 들어온 완전 동일 요청은
    # 1회만 전송한다. 선행 요청 완료 뒤 3초 메모리 캐시 또는 허용된 디스크 캐시를 읽는다.
    if cache_key:
        owner, event = _SINGLE_FLIGHT.claim(cache_key)
        if not owner:
            if isinstance(timeout, tuple):
                per_attempt = sum(float(x) for x in timeout)
            else:
                per_attempt = float(timeout)
            wait_seconds = min(120.0, max(15.0, per_attempt * (max(0, int(max_retries)) + 1) + 20.0))
            deadline = time.monotonic() + wait_seconds
            while not owner:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError(
                        f"{provider_key} 동일 요청이 아직 처리 중입니다. 잠시 후 다시 시도하세요."
                    )
                event.wait(remaining)
                cached, _cache_status = _cached_response()
                if cached is not None:
                    api_quota_service().record_cache_hit(provider_key, operation_key)
                    performance_metrics().record(
                        "http_cache", provider_key, 0.0, ok=True, status="COALESCED_HIT",
                        retries=0, size=len(cached.content), gate_wait_ms=0.0,
                    )
                    return cached
                # 선행 요청이 실패해 캐시가 없다면 이벤트 해제 이후 현재 호출이 새 소유자가 된다.
                owner, event = _SINGLE_FLIGHT.claim(cache_key)

    gate_sem = None
    gate_wait_ms = 0.0
    client = None
    attempts = max(0, int(max_retries)) + 1
    last_exc: Optional[BaseException] = None
    started = time.perf_counter()
    retries_used = 0
    response = None

    try:
        # 회로차단 또는 공급자 게이트 대기 중 예외가 발생해도 single-flight 소유권을
        # 반드시 해제하도록 모든 선행 준비를 동일한 try/finally 범위에 둔다.
        _CIRCUIT.before_request(host)
        gate_sem, gate_wait_ms = _PROVIDER_GATE.acquire(
            provider_key, cancel_callback=cancel_callback
        )
        client = session or _SESSION_POOL.get()
        for attempt in range(attempts):
            if cancel_callback and cancel_callback():
                raise RuntimeError("사용자중지")
            try:
                # 실제 HTTP 전송 직전에 물리 호출 1회를 예약한다.
                api_quota_service().before_request(provider_key, operation_key, cancel_callback=cancel_callback, is_retry=attempt > 0)
                response = client.request(
                    method.upper(),
                    url,
                    params=params,
                    data=data,
                    json=json,
                    headers=headers,
                    timeout=timeout,
                )
                if int(getattr(response, "status_code", 0) or 0) == 429:
                    retry_after = _retry_after_seconds(response) or 60.0
                    api_quota_service().mark_throttled(
                        provider_key, retry_after_seconds=retry_after,
                        reason=f"HTTP 429 / Retry-After {retry_after:.0f}s",
                    )
                if response.status_code in HTTP_RETRY_STATUS_CODES and attempt < attempts - 1:
                    retries_used += 1
                    try:
                        response.close()
                    except Exception:
                        pass
                    _sleep_backoff(attempt, response)
                    continue
                _CIRCUIT.success(host)
                if cache_key and response.status_code == 200:
                    _TRANSIENT_CACHE.put(cache_key, response)
                if cache_allowed and cache_key and response.status_code == 200:
                    api_response_cache().put(cache_key, provider_key, response, ttl)
                return response
            except (ApiQuotaExceeded, HostCircuitOpen):
                raise
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_exc = exc
                _CIRCUIT.failure(host)
                if attempt < attempts - 1:
                    retries_used += 1
                    _sleep_backoff(attempt)
                    continue
                raise
            except Exception as exc:
                last_exc = exc
                raise
    finally:
        if gate_sem is not None:
            try:
                gate_sem.release()
            except Exception:
                pass
        if cache_key and owner:
            _SINGLE_FLIGHT.release(cache_key)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        status = ""
        ok = False
        size = 0
        if response is not None:
            status = str(getattr(response, "status_code", "") or "")
            ok = bool(getattr(response, "ok", False))
            try:
                size = len(getattr(response, "content", b"") or b"")
            except Exception:
                size = 0
        elif last_exc is not None:
            status = type(last_exc).__name__
        performance_metrics().record(
            "http", host, elapsed_ms, ok=ok, status=status, retries=retries_used, size=size, gate_wait_ms=gate_wait_ms
        )

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("요청 실패")

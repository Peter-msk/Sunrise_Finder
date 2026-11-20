# -*- coding: utf-8 -*-
"""API 진단 공통 모델과 네트워크 경계."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import time
from typing import Any, List, Mapping, Optional, Tuple

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

from ...clients.http_util import request_with_retry
from ...security.sanitizer import redact_text, safe_exception_message


@dataclass
class ApiCommunicationResult:
    service: str
    operation: str
    ok: bool
    status: str
    http_status: int = 0
    latency_ms: int = 0
    result_count: int = 0
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["detail"] = redact_text(data.get("detail", ""))
        return data


@dataclass
class ApiCommunicationReport:
    started_at: str
    finished_at: str
    sample_address: str
    sample_poi: str
    results: List[ApiCommunicationResult]
    network_available: bool

    @property
    def passed(self) -> int:
        return sum(1 for item in self.results if item.ok)

    @property
    def failed(self) -> int:
        return sum(1 for item in self.results if not item.ok)

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "sample_address": self.sample_address,
            "sample_poi": self.sample_poi,
            "network_available": self.network_available,
            "passed": self.passed,
            "failed": self.failed,
            "results": [item.to_dict() for item in self.results],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    def to_text(self) -> str:
        lines = [
            "Sunrise Finder API communication diagnostics",
            f"started_at={self.started_at}",
            f"finished_at={self.finished_at}",
            f"network_available={self.network_available}",
            f"passed={self.passed}",
            f"failed={self.failed}",
            "",
        ]
        for item in self.results:
            lines.append(
                f"[{item.service}] {item.operation}: {item.status} "
                f"http={item.http_status or '-'} latency_ms={item.latency_ms} "
                f"count={item.result_count} detail={redact_text(item.detail)}"
            )
        return "\n".join(lines)


class ApiDiagnosticsBase:
    def __init__(
        self,
        keys: Mapping[str, str],
        *,
        connect_timeout: float = 4.0,
        read_timeout: float = 8.0,
        session: Any = None,
    ) -> None:
        self.keys = {str(k): str(v or "").strip() for k, v in dict(keys).items()}
        self.timeout: Tuple[float, float] = (float(connect_timeout), float(read_timeout))
        self.session = session or (requests.Session() if requests is not None else None)

    @staticmethod
    def _now_iso() -> str:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")

    @staticmethod
    def _elapsed_ms(start: float) -> int:
        return max(0, int(round((time.perf_counter() - start) * 1000)))

    @staticmethod
    def _json_or_none(resp: Any) -> Optional[dict[str, Any]]:
        try:
            data = resp.json()
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    @staticmethod
    def _http_category(status_code: int) -> str:
        if status_code in {401, 403}:
            return "AUTH_ERROR"
        if status_code == 429:
            return "RATE_LIMIT"
        if 400 <= status_code < 500:
            return "REQUEST_ERROR"
        if status_code >= 500:
            return "SERVER_ERROR"
        return "HTTP_ERROR"

    @staticmethod
    def _message_category(message: str, default: str = "API_ERROR") -> str:
        lowered = str(message or "").lower()
        auth_tokens = (
            "service key", "servicekey", "api key", "apikey", "승인되지 않은", "등록되지",
            "인증", "unauthorized", "forbidden", "invalid key", "permission",
        )
        return "AUTH_ERROR" if any(token in lowered for token in auth_tokens) else default

    @staticmethod
    def _response_excerpt(resp: Any, limit: int = 300) -> str:
        text = str(getattr(resp, "text", "") or "").strip()
        return redact_text(text[:limit])

    def _missing_key(self, service: str, operation: str, key_name: str) -> ApiCommunicationResult:
        return ApiCommunicationResult(
            service=service,
            operation=operation,
            ok=False,
            status="NO_KEY",
            detail=f"{key_name}가 인식되지 않았습니다.",
        )

    def _network_error(self, service: str, operation: str, start: float, exc: BaseException) -> ApiCommunicationResult:
        detail = safe_exception_message(exc)
        lowered = detail.lower()
        status = "DNS_ERROR" if any(
            token in lowered for token in (
                "name or service not known", "failed to resolve", "nodename nor servname", "getaddrinfo"
            )
        ) else "NETWORK_ERROR"
        return ApiCommunicationResult(
            service=service,
            operation=operation,
            ok=False,
            status=status,
            latency_ms=self._elapsed_ms(start),
            detail=detail[:500],
        )

    @staticmethod
    def _provider_for_url(url: str) -> str:
        value = str(url or "").lower()
        if "vworld.kr" in value:
            return "VWORLD"
        if "juso.go.kr" in value:
            return "JUSO"
        if "kakaomobility.com" in value:
            return "KAKAO_ROUTE"
        if "kakao.com" in value:
            return "KAKAO"
        if "naveropenapi" in value:
            return "NAVER_ROUTE"
        if "tmap" in value and "/routes" in value:
            return "TMAP_ROUTE"
        if "tmap" in value:
            return "TMAP_POI"
        if "bldrgsthubservice" in value:
            return "BUILDING_HUB"
        return "PUBLIC_DATA"

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        if self.session is None:
            raise RuntimeError("requests 패키지가 없습니다.")
        kwargs.setdefault("timeout", self.timeout)
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("User-Agent", "Sunrise-Finder-API-Diagnostics/2.0.0")
        headers.setdefault("Accept", "application/json, text/plain, */*")
        return request_with_retry(
            method,
            url,
            headers=headers,
            session=self.session,
            max_retries=0,
            provider=self._provider_for_url(url),
            operation="diagnostic",
            use_cache=False,
            **kwargs,
        )


__all__ = ["ApiCommunicationResult", "ApiCommunicationReport", "ApiDiagnosticsBase"]

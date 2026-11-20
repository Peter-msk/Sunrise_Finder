# -*- coding: utf-8 -*-
"""Sunrise Finder common error taxonomy.

UI receives a short safe message while logs may keep a developer detail. Secret values
must never be placed in either field by callers.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..security.sanitizer import anonymize_path, redact_text


@dataclass(frozen=True)
class ErrorContext:
    error_code: str
    user_message: str
    developer_detail: str = ""
    feature: str = ""
    task_id: str = ""
    provider: str = ""
    retryable: bool = False


class SunriseError(RuntimeError):
    code = "SUNRISE_ERROR"
    default_message = "작업을 완료하지 못했습니다."
    retryable = False

    def __init__(self, message: str = "", *, detail: str = "", feature: str = "", task_id: str = "", provider: str = "") -> None:
        super().__init__(message or self.default_message)
        self.user_message = message or self.default_message
        self.detail = detail
        self.feature = feature
        self.task_id = task_id
        self.provider = provider

    def context(self) -> ErrorContext:
        return ErrorContext(
            error_code=self.code,
            user_message=anonymize_path(redact_text(self.user_message))[:800],
            developer_detail=anonymize_path(redact_text(self.detail))[:1600],
            feature=redact_text(self.feature)[:120],
            task_id=redact_text(self.task_id)[:120],
            provider=redact_text(self.provider)[:120],
            retryable=self.retryable,
        )


class ProjectStorageError(SunriseError):
    code = "PROJECT_STORAGE"
    default_message = "프로젝트 파일을 저장하거나 읽는 중 오류가 발생했습니다."


class ProjectMigrationError(SunriseError):
    code = "PROJECT_MIGRATION"
    default_message = "프로젝트 형식을 현재 버전으로 변환하지 못했습니다."


class ProviderNetworkError(SunriseError):
    code = "PROVIDER_NETWORK"
    default_message = "외부 서비스 연결에 실패했습니다."
    retryable = True


class ProviderAuthenticationError(SunriseError):
    code = "PROVIDER_AUTH"
    default_message = "외부 서비스 인증정보를 확인해 주세요."


class ProviderQuotaError(SunriseError):
    code = "PROVIDER_QUOTA"
    default_message = "외부 서비스 사용 한도에 도달했습니다."
    retryable = True


class GeometryValidationError(SunriseError):
    code = "GEOMETRY_VALIDATION"
    default_message = "공간자료 형상을 확인해 주세요."


class CoordinateSystemError(SunriseError):
    code = "COORDINATE_SYSTEM"
    default_message = "좌표계 또는 좌표값을 확인해 주세요."


class UpdatePackageError(SunriseError):
    code = "UPDATE_PACKAGE"
    default_message = "업데이트 패키지를 검증하지 못했습니다."


class WorkerCancelledError(SunriseError):
    code = "WORKER_CANCELLED"
    default_message = "사용자가 작업을 중지했습니다."


class BuildContractError(SunriseError):
    code = "BUILD_CONTRACT"
    default_message = "빌드 또는 패키지 계약 검증에 실패했습니다."


def error_context(exc: BaseException, *, feature: str = "", task_id: str = "", provider: str = "") -> ErrorContext:
    if isinstance(exc, SunriseError):
        return exc.context()
    text = str(exc or "")
    lower = text.lower()
    if isinstance(exc, TimeoutError) or any(token in lower for token in ("timeout", "timed out", "시간 초과")):
        mapped = ProviderNetworkError(detail=text, feature=feature, task_id=task_id, provider=provider)
        return mapped.context()
    if any(token in lower for token in ("401", "403", "unauthorized", "forbidden", "인증", "api key")):
        mapped = ProviderAuthenticationError(detail=text, feature=feature, task_id=task_id, provider=provider)
        return mapped.context()
    if any(token in lower for token in ("429", "quota", "rate limit", "사용 한도", "요청 한도")):
        mapped = ProviderQuotaError(detail=text, feature=feature, task_id=task_id, provider=provider)
        return mapped.context()
    if any(token in lower for token in ("cancelled", "canceled", "취소", "사용자중지", "사용자 중지")):
        mapped = WorkerCancelledError(detail=text, feature=feature, task_id=task_id, provider=provider)
        return mapped.context()
    return ErrorContext(
        error_code=type(exc).__name__.upper()[:80],
        user_message="작업 중 오류가 발생했습니다. 자세한 내용은 진단 로그를 확인해 주세요.",
        developer_detail=anonymize_path(redact_text(text))[:1600],
        feature=redact_text(feature)[:120],
        task_id=redact_text(task_id)[:120],
        provider=redact_text(provider)[:120],
        retryable=False,
    )

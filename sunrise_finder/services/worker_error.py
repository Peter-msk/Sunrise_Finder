# -*- coding: utf-8 -*-
"""Worker 예외를 개발자 로그와 사용자 메시지로 분리한다."""
from __future__ import annotations

from .errors import error_context
from .logging_service import get_logger
from .session_recovery import SessionRecovery

_logger = get_logger("worker")


def worker_error_message(exc: BaseException, *, feature: str = "", provider: str = "") -> str:
    """Log sanitized diagnostic detail while returning only a safe UI message."""
    ctx = error_context(exc, feature=feature, provider=provider)
    SessionRecovery.record_error(ctx.error_code, ctx.feature)
    _logger.exception(
        "worker failed feature=%s code=%s provider=%s detail=%s",
        ctx.feature,
        ctx.error_code,
        ctx.provider,
        ctx.developer_detail,
    )
    return f"{ctx.user_message}\n오류 코드: {ctx.error_code}"

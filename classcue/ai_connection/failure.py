"""Preserve machine-readable API failures across sanitized exception boundaries.
识别可向任务和界面报告的外部 AI 连接错误。
"""

from __future__ import annotations


class ApiUnavailable(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def api_failure(error: BaseException, *, exclude_input_errors: bool = False) -> BaseException | None:
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        status = getattr(current, "status_code", None)
        if exclude_input_errors and getattr(current, "code", None) in (
            "context_length_exceeded", "content_policy_violation", "content_filter",
        ):
            return None
        if (
            isinstance(current, (ApiUnavailable, ConnectionError, TimeoutError))
            or type(current).__name__ in {"APIConnectionError", "APITimeoutError"}
            or isinstance(status, int) and (
                status in {400, 401, 403, 404, 405, 408, 422, 429} or status >= 500
            )
        ):
            return current
        current = current.__cause__ or current.__context__
    return None

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional


class VidPlateError(Exception):
    """Any failed call.

    ``status`` is the HTTP status (0 when no response arrived: network error or timeout), ``type`` and ``code`` come
    from the API's error body, and ``request_id`` is the X-Request-Id to quote when asking for help.
    """

    def __init__(
        self,
        *,
        status: int,
        type: str,
        code: str,
        message: str,
        param: Optional[str] = None,
        errors: Optional[List[Dict[str, Any]]] = None,
        request_id: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        body: Any = None,
        retry_after: Optional[float] = None,
    ) -> None:
        parts = [p for p in (f"status {status}" if status else "", f"code {code}" if code else "", f"request {request_id}" if request_id else "") if p]
        super().__init__(f"{message} ({', '.join(parts)})" if parts else message)
        self.status = status
        self.type = type
        self.code = code
        self.message = message
        self.param = param
        self.errors = errors
        self.request_id = request_id
        self.headers: Mapping[str, str] = headers or {}
        self.body = body
        self.retry_after = retry_after

    @classmethod
    def from_response(cls, status: int, headers: Mapping[str, str], body: Any, retry_after: Optional[float] = None) -> "VidPlateError":
        err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}

        def text(key: str) -> Optional[str]:
            value = err.get(key)
            return value if isinstance(value, str) else None

        return cls(
            status=status,
            type=text("type") or ("api_error" if status >= 500 else "invalid_request"),
            code=text("code") or f"http_{status}",
            message=text("message") or f"HTTP {status}",
            param=text("param"),
            errors=err.get("errors") if isinstance(err.get("errors"), list) else None,
            request_id=text("request_id") or headers.get("x-request-id"),
            headers=headers,
            body=body,
            retry_after=retry_after,
        )


class VidPlateWaitTimeout(Exception):
    """wait_for_render / wait_for_media_job gave up before a final status. ``last`` is the last object seen."""

    def __init__(self, message: str, last: Any) -> None:
        super().__init__(message)
        self.last = last


class VidPlateSignatureError(Exception):
    """construct_event could not verify the VidPlate-Signature header."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"Webhook signature verification failed: {reason}")
        self.reason = reason

from __future__ import annotations

import json
import random
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence
from urllib.parse import quote, urlencode

from . import webhooks as _webhooks
from ._errors import VidPlateError, VidPlateWaitTimeout
from ._generated import DEFAULT_BASE_URL, OPERATIONS, STATUS_ENUMS, GeneratedOperations, MediaJob, Render
from ._transport import HttpRequest, HttpResponse, Transport, UrllibTransport

SDK_VERSION = "0.4.0"

_SAFE_METHODS = {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}
# 429 codes that mean a quota or allowance is used up: waiting a few seconds does not help, so never retried.
_NON_RETRYABLE_429_CODES = {"quota_exceeded", "video_minutes_exceeded", "static_outputs_exceeded"}
# Statuses that mean "still going". Every other value in the spec's status enum is treated as final.
_IN_PROGRESS = {"queued", "pending", "processing", "running", "rendering", "waiting_for_node", "waiting_for_input"}


def _final(values: Sequence[str]) -> List[str]:
    return [s for s in values if s not in _IN_PROGRESS and not s.startswith("waiting_")]


TERMINAL_RENDER_STATUSES: List[str] = _final(STATUS_ENUMS.get("Render", []))
TERMINAL_MEDIA_JOB_STATUSES: List[str] = _final(STATUS_ENUMS.get("MediaJob", []))


@dataclass
class ApiResponse:
    data: Any
    status: int
    headers: Mapping[str, str]
    request_id: Optional[str]


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _query_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _encode_query(query: Optional[Mapping[str, Any]]) -> str:
    if not query:
        return ""
    pairs = []
    for key, value in query.items():
        if value is None:
            continue
        for v in value if isinstance(value, (list, tuple)) else [value]:
            pairs.append((key, _query_value(v)))
    return urlencode(pairs)


class Client(GeneratedOperations):
    """VidPlate API client.

    Every operation in the OpenAPI document is a snake_case method, for example ``client.create_render(body)``,
    ``client.get_render("rnd_...")`` or ``client.list_renders(status="completed")``. ``client.call("createRender",
    body=...)`` does the same by operationId.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        max_retries: int = 3,
        timeout: float = 60.0,
        transport: Optional[Transport] = None,
        *,
        max_retry_after: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
        idempotency_key_factory: Callable[[], str] = lambda: str(uuid.uuid4()),
        user_agent: Optional[str] = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Client needs an api_key (vpk_live_... or vpk_test_...).")
        self._api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.timeout = timeout
        self._transport: Transport = transport or UrllibTransport()
        self._max_retry_after = max_retry_after
        self._sleep = sleep
        self._new_idempotency_key = idempotency_key_factory
        self._user_agent = user_agent or f"vidplate-python/{SDK_VERSION}"

    # ----- low level -------------------------------------------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]] = None,
        body: Any = None,
        idempotency_key: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        retry_unsafe: Optional[bool] = None,
    ) -> Any:
        """Low-level request. Returns the parsed JSON body."""
        return self.request_with_response(
            method,
            path,
            query=query,
            body=body,
            idempotency_key=idempotency_key,
            headers=headers,
            timeout=timeout,
            max_retries=max_retries,
            retry_unsafe=retry_unsafe,
        ).data

    def request_with_response(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]] = None,
        body: Any = None,
        idempotency_key: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        retry_unsafe: Optional[bool] = None,
    ) -> ApiResponse:
        """Like request(), but also returns the status, headers and X-Request-Id."""
        method = method.upper()
        url = self.base_url + (path if path.startswith("/") else "/" + path)
        qs = _encode_query(query)
        if qs:
            url += "?" + qs
        all_headers: Dict[str, str] = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._api_key}",
            "User-Agent": self._user_agent,
        }
        all_headers.update(headers or {})
        payload: Optional[bytes] = None
        if body is not None:
            all_headers["Content-Type"] = "application/json"
            payload = json.dumps(body).encode("utf-8")
        if idempotency_key:
            all_headers["Idempotency-Key"] = idempotency_key
        unsafe_ok = retry_unsafe if retry_unsafe is not None else (method in _SAFE_METHODS or bool(idempotency_key))
        retries = self.max_retries if max_retries is None else max_retries
        per_attempt = self.timeout if timeout is None else timeout

        attempt = 0
        while True:
            can_retry = attempt < retries
            try:
                res: HttpResponse = self._transport(HttpRequest(method, url, dict(all_headers), payload, per_attempt))
            except OSError as err:
                if can_retry and unsafe_ok:
                    self._sleep(self._backoff(attempt))
                    attempt += 1
                    continue
                timed_out = bool(getattr(err, "timeout", False))
                raise VidPlateError(
                    status=0,
                    type="timeout" if timed_out else "connection_error",
                    code="request_timeout" if timed_out else "connection_failed",
                    message=str(err),
                ) from err

            data: Any = None
            if res.body:
                text = res.body.decode("utf-8", errors="replace")
                try:
                    data = json.loads(text)
                except ValueError:
                    data = text
            request_id = res.headers.get("x-request-id")
            if 200 <= res.status < 300:
                return ApiResponse(data, res.status, res.headers, request_id)

            retry_after = _parse_retry_after(res.headers.get("retry-after"))
            error = VidPlateError.from_response(res.status, res.headers, data, retry_after)
            if can_retry and res.status == 429 and error.code not in _NON_RETRYABLE_429_CODES:
                if retry_after is not None and retry_after > self._max_retry_after:
                    raise error
                self._sleep(retry_after if retry_after is not None else self._backoff(attempt))
                attempt += 1
                continue
            if can_retry and unsafe_ok and (res.status >= 500 or res.status == 408):
                wait = retry_after if retry_after is not None and retry_after <= self._max_retry_after else self._backoff(attempt)
                self._sleep(wait)
                attempt += 1
                continue
            raise error

    def _backoff(self, attempt: int) -> float:
        base: float = min(8.0, 0.5 * (2**attempt))
        return base * (0.5 + random.random() * 0.5)

    # ----- operations ------------------------------------------------------------------------------------------

    def call(
        self,
        operation_id: str,
        *,
        path_params: Optional[Mapping[str, Any]] = None,
        query: Optional[Mapping[str, Any]] = None,
        body: Any = None,
        idempotency_key: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        """Calls an operation by its operationId, for example call("getRender", path_params={"render_id": "rnd_..."})."""
        return self._call_operation(
            operation_id,
            path_params=path_params,
            query=query,
            body=body,
            idempotency_key=idempotency_key,
            headers=headers,
            timeout=timeout,
        )

    def _call_operation(
        self,
        operation_id: str,
        *,
        path_params: Optional[Mapping[str, Any]] = None,
        query: Optional[Mapping[str, Any]] = None,
        body: Any = None,
        idempotency_key: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        info = OPERATIONS.get(operation_id)
        if info is None:
            raise ValueError(f"Unknown operation {operation_id}")
        path = info["path"]
        for name in info["path_params"]:
            value = (path_params or {}).get(name)
            if value is None or value == "":
                raise ValueError(f"{operation_id}: missing path parameter {name}")
            path = path.replace("{" + name + "}", quote(str(value), safe=""))
        if info["body_required"] and body is None:
            raise ValueError(f"{operation_id}: a request body is required")
        if idempotency_key is None and info["idempotency"] != "none":
            idempotency_key = self._new_idempotency_key()
        return self.request(
            info["method"],
            path,
            query=query,
            body=body if info["has_body"] else None,
            idempotency_key=idempotency_key,
            headers=headers,
            timeout=timeout,
        )

    # ----- helpers ---------------------------------------------------------------------------------------------

    def paginate(
        self,
        operation_id: str,
        query: Optional[Mapping[str, Any]] = None,
        *,
        path_params: Optional[Mapping[str, Any]] = None,
        max_pages: Optional[int] = None,
        **query_kwargs: Any,
    ) -> Iterator[Dict[str, Any]]:
        """Yields every item of a cursor-paginated list, fetching pages as needed.

        for render in client.paginate("listRenders", status="completed"): ...
        """
        base: Dict[str, Any] = dict(query or {})
        base.update(query_kwargs)
        cursor = base.get("starting_after")
        page = 0
        while max_pages is None or page < max_pages:
            q = dict(base)
            if cursor:
                q["starting_after"] = cursor
            result = self._call_operation(operation_id, path_params=path_params, query=q)
            for item in (result or {}).get("data") or []:
                yield item
            if not (result or {}).get("has_more") or not result.get("next_cursor"):
                return
            cursor = result["next_cursor"]
            page += 1

    def wait_for_render(
        self,
        render_id: str,
        *,
        interval: float = 2.0,
        timeout: float = 900.0,
        on_poll: Optional[Callable[[Render], None]] = None,
    ) -> Render:
        """Polls GET /renders/{render_id} until a final status, and returns the render (completed or not)."""
        return self._wait(lambda: self.get_render(render_id), TERMINAL_RENDER_STATUSES, f"render {render_id}", interval, timeout, on_poll)

    def wait_for_media_job(
        self,
        media_job_id: str,
        *,
        interval: float = 2.0,
        timeout: float = 900.0,
        on_poll: Optional[Callable[[MediaJob], None]] = None,
    ) -> MediaJob:
        """Polls GET /media-jobs/{media_job_id} until a final status, and returns the job."""
        return self._wait(lambda: self.get_media_job(media_job_id), TERMINAL_MEDIA_JOB_STATUSES, f"media job {media_job_id}", interval, timeout, on_poll)

    def _wait(self, fetch_once: Callable[[], Any], terminal: Sequence[str], label: str, interval: float, timeout: float, on_poll: Optional[Callable[[Any], None]]) -> Any:
        deadline = time.monotonic() + timeout
        while True:
            current = fetch_once()
            if on_poll:
                on_poll(current)
            status = current.get("status") if isinstance(current, dict) else None
            if status in terminal:
                return current
            if time.monotonic() + interval > deadline:
                raise VidPlateWaitTimeout(f"Timed out waiting for {label} (last status {status})", current)
            self._sleep(interval)

    # Webhook helpers, also available as vidplate.verify_webhook / vidplate.webhooks.
    verify_webhook = staticmethod(_webhooks.verify_webhook)
    construct_event = staticmethod(_webhooks.construct_event)

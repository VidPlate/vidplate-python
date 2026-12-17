"""HTTP transport. The default uses urllib from the standard library, so the package has no dependencies.

A transport is any callable taking an HttpRequest and returning an HttpResponse. Raise TransportError (or any
OSError) when no response arrived, so the client can retry it.
"""

from __future__ import annotations

import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Dict, Mapping, Optional


@dataclass
class HttpRequest:
    method: str
    url: str
    headers: Dict[str, str]
    body: Optional[bytes] = None
    timeout: Optional[float] = None


@dataclass
class HttpResponse:
    status: int
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""

    def __post_init__(self) -> None:
        # Header lookups are case-insensitive: store lower-case names.
        self.headers = {str(k).lower(): str(v) for k, v in dict(self.headers).items()}


class TransportError(OSError):
    """No response arrived (connection failure or timeout)."""

    def __init__(self, message: str, *, timeout: bool = False) -> None:
        super().__init__(message)
        self.timeout = timeout


Transport = Callable[[HttpRequest], HttpResponse]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


class UrllibTransport:
    """Default transport (standard library only)."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirect)

    def __call__(self, request: HttpRequest) -> HttpResponse:
        req = urllib.request.Request(request.url, data=request.body, method=request.method, headers=dict(request.headers))
        try:
            with self._opener.open(req, timeout=request.timeout) as res:
                return HttpResponse(res.status, dict(res.headers.items()), res.read())
        except urllib.error.HTTPError as err:
            body = err.read() if err.fp is not None else b""
            return HttpResponse(err.code, dict(err.headers.items()) if err.headers else {}, body)
        except (socket.timeout, TimeoutError) as err:
            raise TransportError(f"No response within {request.timeout} s", timeout=True) from err
        except urllib.error.URLError as err:
            is_timeout = isinstance(err.reason, (socket.timeout, TimeoutError))
            raise TransportError(f"Could not reach {request.url}: {err.reason}", timeout=is_timeout) from err

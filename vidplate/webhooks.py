"""Webhook signature checks.

    VidPlate-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "{t}.{raw body}" keyed with the endpoint secret>

During a secret rotation the header carries two v1= values (new and previous secret) for 24 hours. This matches the
server's own check: parse t and every v1, reject a t outside the tolerance, then compare in constant time.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple, Union

from ._errors import VidPlateSignatureError

SIGNATURE_HEADER = "VidPlate-Signature"
DEFAULT_TOLERANCE_SECONDS = 300

RawBody = Union[bytes, bytearray, str]
Secret = Union[str, Sequence[str]]

_T_RE = re.compile(r"^\d{1,12}$")
_V1_RE = re.compile(r"^[0-9a-fA-F]{64}$")


@dataclass(frozen=True)
class WebhookVerifyResult:
    valid: bool
    timestamp: Optional[int] = None
    reason: Optional[str] = None  # malformed_header | timestamp_out_of_tolerance | signature_mismatch

    def __bool__(self) -> bool:
        return self.valid


def _as_bytes(raw_body: RawBody) -> bytes:
    return raw_body.encode("utf-8") if isinstance(raw_body, str) else bytes(raw_body)


def _secrets(secret: Secret) -> List[str]:
    return [s for s in ([secret] if isinstance(secret, str) else list(secret)) if s]


def _hmac_hex(secret: str, timestamp: int, raw_body: RawBody) -> str:
    return hmac.new(secret.encode("utf-8"), f"{timestamp}.".encode("utf-8") + _as_bytes(raw_body), hashlib.sha256).hexdigest()


def parse_signature_header(header: Optional[str]) -> Tuple[Optional[int], List[str]]:
    timestamp: Optional[int] = None
    signatures: List[str] = []
    for part in str(header or "").split(","):
        name, _, value = part.strip().partition("=")
        if name == "t" and _T_RE.match(value):
            timestamp = int(value)
        if name == "v1" and _V1_RE.match(value):
            signatures.append(value.lower())
    return timestamp, signatures


def verify_webhook(
    raw_body: RawBody,
    header: Optional[str],
    secret: Secret,
    tolerance: int = DEFAULT_TOLERANCE_SECONDS,
    now: Optional[int] = None,
) -> WebhookVerifyResult:
    """Checks a delivery. Pass the raw request body exactly as received, before any JSON parsing.

    The result is truthy when valid. ``secret`` may be a list, for example while you switch to a rotated secret.
    """
    timestamp, signatures = parse_signature_header(header)
    if timestamp is None or not signatures:
        return WebhookVerifyResult(False, reason="malformed_header")
    current = int(time.time()) if now is None else now
    if abs(current - timestamp) > tolerance:
        return WebhookVerifyResult(False, reason="timestamp_out_of_tolerance")
    for s in _secrets(secret):
        expected = _hmac_hex(s, timestamp, raw_body)
        if any(hmac.compare_digest(expected, candidate) for candidate in signatures):
            return WebhookVerifyResult(True, timestamp=timestamp)
    return WebhookVerifyResult(False, reason="signature_mismatch")


def construct_event(
    raw_body: RawBody,
    header: Optional[str],
    secret: Secret,
    tolerance: int = DEFAULT_TOLERANCE_SECONDS,
    now: Optional[int] = None,
) -> Any:
    """Verifies the delivery and returns the parsed event, or raises VidPlateSignatureError."""
    result = verify_webhook(raw_body, header, secret, tolerance=tolerance, now=now)
    if not result.valid:
        raise VidPlateSignatureError(result.reason or "invalid")
    return json.loads(_as_bytes(raw_body).decode("utf-8"))


def sign_webhook_payload(raw_body: RawBody, secret: Secret, timestamp: Optional[int] = None) -> str:
    """Builds a header value the way VidPlate does. Useful for testing your own handler."""
    t = int(time.time()) if timestamp is None else timestamp
    return ",".join([f"t={t}"] + [f"v1={_hmac_hex(s, t, raw_body)}" for s in _secrets(secret)])

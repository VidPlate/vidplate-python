"""Client library for the VidPlate API."""

from . import webhooks
from ._client import SDK_VERSION, TERMINAL_MEDIA_JOB_STATUSES, TERMINAL_RENDER_STATUSES, ApiResponse, Client
from ._errors import VidPlateError, VidPlateSignatureError, VidPlateWaitTimeout
from ._generated import API_VERSION, DEFAULT_BASE_URL, OPERATIONS, PAGINATED_OPERATIONS, STATUS_ENUMS
from ._transport import HttpRequest, HttpResponse, Transport, TransportError, UrllibTransport
from .webhooks import SIGNATURE_HEADER, WebhookVerifyResult, construct_event, sign_webhook_payload, verify_webhook

__version__ = SDK_VERSION

__all__ = [
    "API_VERSION",
    "DEFAULT_BASE_URL",
    "OPERATIONS",
    "PAGINATED_OPERATIONS",
    "SDK_VERSION",
    "SIGNATURE_HEADER",
    "STATUS_ENUMS",
    "TERMINAL_MEDIA_JOB_STATUSES",
    "TERMINAL_RENDER_STATUSES",
    "ApiResponse",
    "Client",
    "HttpRequest",
    "HttpResponse",
    "Transport",
    "TransportError",
    "UrllibTransport",
    "VidPlateError",
    "VidPlateSignatureError",
    "VidPlateWaitTimeout",
    "WebhookVerifyResult",
    "construct_event",
    "sign_webhook_payload",
    "verify_webhook",
    "webhooks",
]

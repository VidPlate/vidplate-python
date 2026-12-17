"""Offline smoke tests. Run from the repo root with: python -m unittest discover -s tests -v"""

from __future__ import annotations

import json
import os
import sys
import typing
import unittest
from typing import Any, Callable, Dict, List, Optional, Union
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import vidplate  # noqa: E402
from vidplate import Client, HttpRequest, HttpResponse, TransportError, VidPlateError, webhooks  # noqa: E402
from vidplate import _generated  # noqa: E402

RENDER = {"object": "render", "id": "rnd_1", "status": "queued"}


def reply(status: int, body: Any = None, headers: Optional[Dict[str, str]] = None) -> HttpResponse:
    h = {"Content-Type": "application/json", "X-Request-Id": f"req_{status}"}
    h.update(headers or {})
    return HttpResponse(status, h, b"" if body is None else json.dumps(body).encode("utf-8"))


class FakeTransport:
    def __init__(self, responses: List[Union[HttpResponse, Exception]]) -> None:
        self.responses = list(responses)
        self.requests: List[HttpRequest] = []

    def __call__(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if not self.responses:
            raise AssertionError(f"Unexpected request {request.method} {request.url}")
        nxt = self.responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def make(responses: List[Union[HttpResponse, Exception]]) -> "tuple[Client, FakeTransport, List[float]]":
    transport = FakeTransport(responses)
    sleeps: List[float] = []
    client = Client("vpk_test_abc123", transport=transport, sleep=sleeps.append)
    return client, transport, sleeps


class SmokeTests(unittest.TestCase):
    def test_generated_table_and_types(self) -> None:
        self.assertGreaterEqual(len(vidplate.OPERATIONS), 30)
        self.assertEqual(vidplate.OPERATIONS["createRender"]["idempotency"], "required")
        self.assertEqual(vidplate.OPERATIONS["getRender"]["path_params"], ["render_id"])
        self.assertIn("listRenders", vidplate.PAGINATED_OPERATIONS)
        self.assertIn("completed", vidplate.TERMINAL_RENDER_STATUSES)
        self.assertNotIn("rendering", vidplate.TERMINAL_RENDER_STATUSES)
        # Every forward reference in the generated TypedDicts resolves.
        for name in dir(_generated):
            obj = getattr(_generated, name)
            if isinstance(obj, type) and hasattr(obj, "__annotations__") and obj.__module__ == _generated.__name__:
                typing.get_type_hints(obj)

    def test_auth_header_and_path(self) -> None:
        client, t, _ = make([reply(200, RENDER)])
        render = client.get_render("rnd_1")
        self.assertEqual(render["id"], "rnd_1")
        req = t.requests[0]
        self.assertEqual(req.method, "GET")
        self.assertEqual(req.url, "https://api.vidplate.app/v1/renders/rnd_1")
        self.assertEqual(req.headers["Authorization"], "Bearer vpk_test_abc123")
        self.assertNotIn("Idempotency-Key", req.headers)

    def test_idempotency_key_reused_on_429_retry(self) -> None:
        client, t, sleeps = make(
            [
                reply(429, {"error": {"type": "rate_limited", "code": "too_many_requests", "message": "Slow down", "request_id": "r"}}, {"Retry-After": "2"}),
                reply(202, RENDER),
            ]
        )
        render = client.create_render({"template_id": "tpl_1", "outputs": [{"format": "feed_4x5"}]})
        self.assertEqual(render["status"], "queued")
        self.assertEqual(len(t.requests), 2)
        key = t.requests[0].headers["Idempotency-Key"]
        self.assertEqual(len(key), 36)
        self.assertEqual(t.requests[1].headers["Idempotency-Key"], key)
        self.assertEqual(sleeps, [2.0])
        self.assertEqual(json.loads(t.requests[0].body or b""), {"template_id": "tpl_1", "outputs": [{"format": "feed_4x5"}]})

    def test_caller_key_and_network_retry(self) -> None:
        client, t, sleeps = make([TransportError("boom"), reply(202, RENDER)])
        client.call("createRender", body={"template_id": "tpl_1", "outputs": [{"format": "a"}]}, idempotency_key="order-42")
        self.assertEqual([r.headers["Idempotency-Key"] for r in t.requests], ["order-42", "order-42"])
        self.assertEqual(len(sleeps), 1)

    def test_quota_429_not_retried(self) -> None:
        client, t, _ = make([reply(429, {"error": {"type": "rate_limited", "code": "static_outputs_exceeded", "message": "x", "request_id": "r"}}, {"Retry-After": "86400"})])
        with self.assertRaises(VidPlateError) as ctx:
            client.create_render({"template_id": "tpl_1", "outputs": [{"format": "a"}]})
        self.assertEqual(ctx.exception.code, "static_outputs_exceeded")
        self.assertEqual(len(t.requests), 1)

    def test_error_mapping(self) -> None:
        body = {"error": {"type": "not_found", "code": "render_not_found", "message": "No such render", "param": "render_id", "request_id": "req_body"}}
        client, t, _ = make([reply(404, body)])
        with self.assertRaises(VidPlateError) as ctx:
            client.get_render("rnd_missing")
        err = ctx.exception
        self.assertEqual((err.status, err.type, err.code, err.param, err.request_id), (404, "not_found", "render_not_found", "render_id", "req_body"))
        self.assertEqual(len(t.requests), 1)

    def test_paginate_two_pages(self) -> None:
        client, t, _ = make(
            [
                reply(200, {"object": "list", "data": [{"id": "rnd_1"}, {"id": "rnd_2"}], "has_more": True, "next_cursor": "rnd_2"}),
                reply(200, {"object": "list", "data": [{"id": "rnd_3"}], "has_more": False, "next_cursor": None}),
            ]
        )
        ids = [r["id"] for r in client.paginate("listRenders", status="completed", limit=2)]
        self.assertEqual(ids, ["rnd_1", "rnd_2", "rnd_3"])
        first = parse_qs(urlparse(t.requests[0].url).query)
        second = parse_qs(urlparse(t.requests[1].url).query)
        self.assertNotIn("starting_after", first)
        self.assertEqual(second["starting_after"], ["rnd_2"])
        self.assertEqual(second["status"], ["completed"])

    def test_list_method_query_kwargs(self) -> None:
        client, t, _ = make([reply(200, {"object": "list", "data": [], "has_more": False, "next_cursor": None})])
        client.list_renders(status="failed", limit=5)
        self.assertEqual(parse_qs(urlparse(t.requests[0].url).query), {"status": ["failed"], "limit": ["5"]})

    def test_wait_for_render(self) -> None:
        client, _, sleeps = make([reply(200, dict(RENDER, status="rendering")), reply(200, dict(RENDER, status="completed"))])
        render = client.wait_for_render("rnd_1", interval=0.01)
        self.assertEqual(render["status"], "completed")
        self.assertEqual(sleeps, [0.01])

    def test_webhook_verify(self) -> None:
        secret = "whsec_test_secret"
        body = json.dumps({"id": "evt_1", "type": "render.completed", "api_version": "v1", "data": {"render_id": "rnd_1"}})
        now = 1762074400
        header = webhooks.sign_webhook_payload(body, secret, now)

        self.assertTrue(vidplate.verify_webhook(body, header, secret, now=now))
        self.assertTrue(vidplate.verify_webhook(body.encode("utf-8"), header, secret, now=now + 10))
        rotated = webhooks.sign_webhook_payload(body, ["whsec_new", secret], now)
        self.assertTrue(vidplate.verify_webhook(body, rotated, secret, now=now))

        self.assertEqual(vidplate.verify_webhook(body.replace("rnd_1", "rnd_2"), header, secret, now=now).reason, "signature_mismatch")
        self.assertEqual(vidplate.verify_webhook(body, header, "whsec_wrong", now=now).reason, "signature_mismatch")
        self.assertEqual(vidplate.verify_webhook(body, header, secret, now=now + 301).reason, "timestamp_out_of_tolerance")
        self.assertEqual(vidplate.verify_webhook(body, "garbage", secret).reason, "malformed_header")

        self.assertEqual(vidplate.construct_event(body, header, secret, now=now)["type"], "render.completed")
        with self.assertRaises(vidplate.VidPlateSignatureError):
            vidplate.construct_event(body + " ", header, secret, now=now)


if __name__ == "__main__":
    unittest.main()

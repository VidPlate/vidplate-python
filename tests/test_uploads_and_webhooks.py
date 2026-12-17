"""Offline tests for the upload flow and the webhook signature scheme. Run from the repo root with: python -m unittest -v"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

import vidplate  # noqa: E402
from test_smoke import make, reply  # noqa: E402

UPLOAD = {
    "object": "upload", "id": "upl_1", "status": "pending", "filename": "product.png", "content_type": "image/png",
    "kind": "image", "size_bytes": 482110,
    "upload": {"method": "PUT", "url": "https://bucket.example/api-uploads/x?X-Amz-Signature=1", "headers": {"Content-Type": "image/png", "Content-Length": "482110"}},
}


class UploadTests(unittest.TestCase):
    def test_create_complete_get(self) -> None:
        client, transport, _ = make([
            reply(201, UPLOAD),
            reply(200, dict(UPLOAD, status="ready", width=1080, height=1350)),
            reply(200, dict(UPLOAD, status="ready")),
        ])
        created = client.create_upload({"filename": "product.png", "content_type": "image/png", "size_bytes": 482110})
        self.assertEqual(created["upload"]["method"], "PUT")

        create_req = transport.requests[0]
        self.assertEqual(create_req.method, "POST")
        self.assertTrue(create_req.url.endswith("/v1/uploads"))
        self.assertEqual(json.loads(create_req.body), {"filename": "product.png", "content_type": "image/png", "size_bytes": 482110})
        self.assertTrue(create_req.headers.get("Idempotency-Key"), "createUpload requires an Idempotency-Key; the client makes one")
        self.assertEqual(create_req.headers.get("Authorization"), "Bearer vpk_test_abc123")

        done = client.complete_upload(created["id"])
        self.assertEqual(done["status"], "ready")
        complete_req = transport.requests[1]
        self.assertEqual(complete_req.method, "POST")
        self.assertTrue(complete_req.url.endswith("/v1/uploads/upl_1/complete"))

        self.assertEqual(client.get_upload("upl_1")["status"], "ready")
        self.assertTrue(transport.requests[2].url.endswith("/v1/uploads/upl_1"))
        self.assertEqual(transport.requests[2].method, "GET")

    def test_own_idempotency_key(self) -> None:
        client, transport, _ = make([reply(201, UPLOAD)])
        client.create_upload({"filename": "a.png", "content_type": "image/png", "size_bytes": 1}, idempotency_key="upload-a-2026-11-23")
        self.assertEqual(transport.requests[0].headers.get("Idempotency-Key"), "upload-a-2026-11-23")


class WebhookSchemeTests(unittest.TestCase):
    """Checks the library against the documented scheme computed by hand, not against its own signer."""

    def test_hand_computed_signature(self) -> None:
        body = b'{"id":"evt_1","type":"render.completed","api_version":"v1","data":{"render":{"id":"rnd_1"}}}'
        secret, t = "whsec_documented", 1762074400
        v1 = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
        header = f"t={t},v1={v1}"
        self.assertTrue(vidplate.verify_webhook(body, header, secret, now=t))
        self.assertEqual(vidplate.webhooks.sign_webhook_payload(body, secret, t), header)
        self.assertEqual(vidplate.construct_event(body, header, secret, now=t)["data"]["render"]["id"], "rnd_1")

    def test_two_v1_values_during_rotation(self) -> None:
        body, t = b'{"id":"evt_2"}', 1762074400
        sig = lambda s: hmac.new(s.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()  # noqa: E731
        header = f"t={t},v1={sig('whsec_new')},v1={sig('whsec_old')}"
        self.assertTrue(vidplate.verify_webhook(body, header, "whsec_old", now=t))
        self.assertTrue(vidplate.verify_webhook(body, header, "whsec_new", now=t))
        self.assertFalse(vidplate.verify_webhook(body, header, "whsec_other", now=t))


if __name__ == "__main__":
    unittest.main()

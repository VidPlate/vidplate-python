# vidplate (Python)

**Install:** `pip install vidplate`. Source: https://github.com/VidPlate/vidplate-python. MIT licence.

A small, typed client for the VidPlate API (`https://api.vidplate.app/v1`). Every operation in the OpenAPI document is a snake_case method, generated from the public OpenAPI document (`https://api.vidplate.app/v1/openapi.json`).

- Bearer auth with a workspace key (`vpk_live_...` or `vpk_test_...`)
- Automatic `Idempotency-Key` (uuid4) on every POST that accepts one, reused on retries
- Retries on 429 `too_many_requests` (honours `Retry-After`), and on 5xx or network errors for safe requests and requests with an Idempotency-Key. Quota 429s (`quota_exceeded`, `video_minutes_exceeded`, `static_outputs_exceeded`) are never retried.
- `VidPlateError` with `status`, `type`, `code`, `param`, `errors` and `request_id`
- `paginate()` generator, `wait_for_render()` and `wait_for_media_job()`
- `verify_webhook()` / `construct_event()` for the `VidPlate-Signature` header
- TypedDicts for every schema, `py.typed` included

Python 3.9 or newer. No dependencies: the default transport uses `urllib` from the standard library, and you can pass your own `transport` (any callable taking an `HttpRequest` and returning an `HttpResponse`).

## Install from source

```sh
git clone https://github.com/VidPlate/vidplate-python.git
pip install ./vidplate-python
# or, editable while you work on it
pip install -e ./vidplate-python
```

## Create a client

```python
import os
import vidplate

client = vidplate.Client(
    api_key=os.environ["VIDPLATE_API_KEY"],  # vpk_live_... or vpk_test_...
    # base_url="https://api.vidplate.app/v1",
    # max_retries=3,
    # timeout=60.0,
    # transport=my_transport,
)
```

Method arguments: path parameters are positional, then the request body (POST); query parameters are keyword arguments. Every method also takes `headers=` and `timeout=`, and POSTs that accept one take `idempotency_key=`.

```python
render = client.get_render("rnd_6729c0a1b2c3d4e5f6a7b8f2")
page = client.list_renders(status="completed", limit=50)

# The same by operationId:
client.call("getRender", path_params={"render_id": "rnd_6729c0a1b2c3d4e5f6a7b8f2"})
```

## Render a template and download the files

```python
import urllib.request

created = client.create_render(
    {
        "template_id": "tpl_6729c0a1b2c3d4e5f6a7b8c9",
        "template_version": 4,
        "fields": {
            "HEADLINE": "Now £19",
            "ACCENT": "#0B6E4F",
            "PRODUCT_SHOT": {"upload_id": "upl_6729c0a1b2c3d4e5f6a7b8e1"},
            "SHOW_TERMS": False,
        },
        "outputs": [
            {"format": "feed_4x5"},
            {"format": "story_9x16", "image_format": "jpg", "image_quality": 85},
        ],
        "external_id": "sku-48213",
        "metadata": {"feed_run": "2026-11-02"},
    },
    idempotency_key="sku-48213-2026-11-02",  # optional: one is generated when you leave it out
)

render = client.wait_for_render(created["id"], interval=3, timeout=600)
if render["status"] != "completed":
    raise RuntimeError(f"Render ended as {render['status']}")

outputs = client.list_render_outputs(render["id"], expires_in=3600)
for output in outputs.get("data", []):
    # A signed URL: no Authorization header needed.
    urllib.request.urlretrieve(output["download_url"], output.get("file_name") or f"{output['id']}.bin")
```

## Run a media job

```python
job = client.create_media_job(
    {
        "operation": "combine",
        "inputs": [
            {"upload_id": "upl_6729c0a1b2c3d4e5f6a7b8e1", "trim": {"start_seconds": 1.5, "end_seconds": 9}},
            {"output_id": "out_6729c0a1b2c3d4e5f6a7b902"},
            {"url": "https://cdn.example.com/broll/beach.mp4", "volume": 40},
        ],
        "combine": {"transition": {"type": "crossfade", "duration_seconds": 0.5}, "audio_crossfade": True},
        "framing": {"mode": "fit", "padding": {"type": "blur"}},
        "outputs": [
            {"aspect_ratio": "9:16", "preset": "tiktok"},
            {"aspect_ratio": "16:9", "resolution": "1080p", "codec": "h264", "max_file_size_mb": 50},
        ],
        "external_reference": "promo-17",
    }
)

# Polls GET /media-jobs/{media_job_id}
done = client.wait_for_media_job(job["id"])
if done["status"] == "completed":
    files = client.list_media_job_outputs(done["id"])
    print([f["download_url"] for f in files.get("data", [])])
```

## Iterate a list

```python
for render in client.paginate("listRenders", status="failed", limit=100):
    print(render["id"], render["status"])
```

`paginate()` passes each page's `next_cursor` back as `starting_after` until `has_more` is false.

## Errors

```python
try:
    client.get_render("rnd_missing")
except vidplate.VidPlateError as err:
    print(err.status, err.type, err.code, err.message, err.request_id)
    raise
```

`status` is 0 when no response arrived (`type` is `connection_error` or `timeout`).

## Verify a webhook (Flask)

Verify against the raw body, before any JSON parsing.

```python
import os
from flask import Flask, abort, request
import vidplate

app = Flask(__name__)

@app.post("/vidplate/webhooks")
def vidplate_webhook():
    raw = request.get_data()  # bytes, exactly as received
    try:
        event = vidplate.construct_event(raw, request.headers.get("VidPlate-Signature"), os.environ["VIDPLATE_WEBHOOK_SECRET"])
    except vidplate.VidPlateSignatureError:
        abort(400)
    if event["type"] == "render.completed":
        pass  # Events carry IDs, never download URLs: fetch the outputs with list_render_outputs.
    return "", 200
```

`vidplate.verify_webhook(raw_body, header, secret, tolerance=300)` returns a result that is truthy when valid, with `.reason` when not (`malformed_header`, `timestamp_out_of_tolerance` or `signature_mismatch`). During a secret rotation the header carries two signatures, and `secret` may also be a list.

## Development

```sh
git clone https://github.com/VidPlate/vidplate-python.git && cd vidplate-python
python -m unittest -v   # offline, fake transport, no installs
```

`vidplate/_generated.py` is generated from the OpenAPI document with each release. Do not edit it by hand; report problems with it as an issue.

## Links

- Docs: https://vidplate.app/developers/docs
- Quick start: https://vidplate.app/developers/docs/quick-start
- API reference: https://vidplate.app/developers/docs/reference
- OpenAPI document: https://api.vidplate.app/v1/openapi.json
- Postman collection: https://vidplate.app/developers/vidplate-api.postman_collection.json
- Source: https://github.com/VidPlate/vidplate-python (issues welcome)
- Example repos:
  - Node.js quick start: https://github.com/VidPlate/node-quickstart
  - Python quick start: https://github.com/VidPlate/python-quickstart
  - JSON to video: https://github.com/VidPlate/json-to-video
  - Batch renders from a CSV: https://github.com/VidPlate/batch-from-csv

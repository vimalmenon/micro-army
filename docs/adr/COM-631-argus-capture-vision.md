# ADR COM-631: Argus capture and vision analysis

| | |
| --- | --- |
| Status | Accepted / Implemented (architecture); Copilot-drafted ADR |
| Date / story | 2026-12-21 / COM-631 |
| Decision owner | Vimal Menon; maintenance boundaries are listed below |
| Scope | URL-to-PNG capture, screenshot storage and API, vision suggestions, admin review |
| Related | COM-217, COM-218, COM-219, COM-220, COM-221, COM-222, COM-223; COM-649 and COM-7636 |
| Source snapshots | `micro-army` at `816b548`; `homelab-army` `origin/main` at `6a9a66b`; `vimalmenon/web` admin checkout at `d798af3` |

## Context and decision

Admins need to save an uploaded image or submit a URL, get a PNG back, and review actionable UI/UX findings. Argus should stay a small library API, not host Chromium. On arm64 k3s, Vimal chose one Kubernetes Job per URL capture on 2026-12-21 (COM-218), superseding the in-process Playwright image from COM-217, which COM-649 reverted. GitHub Actions builds and verifies images; it does not run user captures.

The COM-631 story context reports a capture pod baseline of 27 MiB RSS, peaks of 560–630 MiB, and timings of 1.5 s warm / 13.9 s cold. It also reports OOM kills at 512 MiB and an unsuccessful stock `mcr` Playwright image trial (missing Python package and an 11m28s cold pull). These are historical measurements supplied by the story, not a current benchmark or SLO. The Job requests 256 MiB and limits memory to 1 GiB. The original COM-218 implementation used a 120 s Job deadline; COM-7636 made it configurable with a 600 s default. Argus allows 30 upload attempts per IP per 300 s by default, including capture callbacks.

## Components and ownership

| Component | Responsibility / contract |
| --- | --- |
| Capture Job (`micro-army/services/capture`) | Run headless Chromium once, render a PNG, upload it to Argus, and exit. No direct Clio or S3 writes. |
| Argus | Screenshot library; write metadata to Clio, hand image bytes to Atlas, create and inspect Jobs via Kubernetes, trigger Hestia after an ID-linked image upload. |
| Hestia | Admin gateway and image proxy; generation and read API for persisted reviews; design prompt, Athena grounding, DashScope client, and suggestion writes to Clio. |
| Clio / DynamoDB | Structured records in apps `screenshots` and `screenshot-suggestions`; the shared ID ties the records together. |
| Atlas / S3 | Store and serve images: `POST /upload`, `GET /bytes`, `DELETE /delete`. |
| Athena | Supplies wiki article `design-standards`; Hestia owns the embedded fallback and shared component library list. |
| Admin (`vimalmenon/web`) | `ScreenshotsPage` presents upload, capture metadata, thumbnails, review and follow-up actions. Calls Hestia, not Argus or Atlas from the browser. |
| Platform (`homelab-army`, ArgoCD, GHCR) | Namespace, service account/RBAC and deployment configuration; build workflows publish GHCR images, ArgoCD reconciles manifests. |

```mermaid
flowchart LR
    Admin["Admin ScreenshotsPage"] -->|admin API| Hestia
    Hestia -->|library proxy| Argus
    Argus -->|create and inspect| K8s["Kubernetes Jobs API"]
    K8s -->|runs| Capture["Capture Job: Chromium"]
    Capture -->|renders| Target["Target website"]
    Capture -->|PNG callback| Argus
    Argus -->|metadata and suggestion reads| Clio["Clio / DynamoDB"]
    Argus -->|image upload and delete| Atlas["Atlas / S3"]
    Argus -->|background trigger| Hestia
    Hestia -->|image bytes| Atlas
    Hestia -->|review reads and writes| Clio
    Hestia -->|design standards| Athena
    Hestia -->|image and prompt| DashScope
    ArgoCD -->|sync manifests| K8s
    GHCR -->|capture image| Capture
```

## Capture-to-review flow

1. The admin posts a URL to Hestia, which forwards it to Argus `POST /upload`. Argus generates an ID, attempts to save a `pending` reference in Clio, and creates `capture-<id>` using that ID. The response does not wait for Chromium.
2. The Job renders a headless full-page PNG and posts it to Argus `/upload` with `screenshot_id`, base64 `data`, the source URL, and screen tags.
3. Argus uploads to Atlas, stores the returned `s3_key` and Atlas byte URL on the same record, marks it `done`, and clears `capture_error`. If patching does not return a complete record, Argus attempts a full write under the same ID.
4. Argus schedules `POST /api/v1/internal/capture-suggestions` as a FastAPI background task, sending the screenshot ID and `X-API-Key`. Hestia gets the wiki standards (or uses the fallback), reads the screenshot from Argus, downloads its Atlas image and sends a PNG data URL plus prompt to DashScope.
5. Hestia parses and normalizes the model output and attempts to persist one result per screenshot, including failures. Suggestion errors do not roll back capture or image storage.
6. Argus detail, capture-status and suggestions reads reconcile pending/running records against the Job; the list route does not. The admin loads the list and persisted suggestions through Hestia and can refresh or select **Review** to generate again. There is no timer-based polling in this page. Suggestions can become a story or be sent to PO or Oracle.

```mermaid
sequenceDiagram
    participant UI as Admin
    participant H as Hestia
    participant A as Argus
    participant C as Clio
    participant K as Kubernetes
    participant J as Capture Job
    participant S as Atlas
    participant W as Athena
    participant V as DashScope
    UI->>H: POST /api/v1/screenshots (url)
    H->>A: POST /upload (url)
    A->>C: Write pending screenshot
    A->>K: Create capture-ID Job
    A-->>H: ScreenshotRecord
    H-->>UI: Pending record
    K->>J: Start capture container
    J->>J: Render full-page PNG
    J->>A: POST /upload (screenshot_id, data, url)
    A->>S: POST /upload
    S-->>A: s3_key
    A->>C: Store image link and mark done
    A-->>J: ScreenshotRecord
    A->>H: Background POST /api/v1/internal/capture-suggestions
    H->>W: GET /wiki/design-standards
    H->>A: GET /screenshots/ID
    H->>S: GET screenshot byte URL
    H->>V: POST /chat/completions (image and prompt)
    V-->>H: Model text
    H->>C: Write screenshot-suggestions by ID
    UI->>H: Refresh list and GET /api/v1/screenshots/ID/suggestions
    H->>A: GET /screenshots
    H->>C: Read persisted review
    H-->>UI: Records and review results
```

## Capture service and Job

| CLI flag | Contract |
| --- | --- |
| `--url` | Required. Trim edges, then require absolute HTTP(S) with a hostname and no remaining whitespace. Rejects blank, relative, `ftp:`, `javascript:`, and `file:` URLs. |
| `--screenshot-id` | Required. Identifier for the Argus callback and logs. |
| `--argus-url` | Defaults to `ARGUS_SVC_URL` or `http://argus.microservices.svc.cluster.local:8000`. The Job passes it explicitly. |
| `--scene`, `--website`, `--scope` | Optional tags, default `""`; scope is metadata, not a selector or crop. |
| `--viewport` | CLI default `desktop`; only literal `mobile` is 390×844, all other values render 1440×900. The Job passes the stored tag even when blank. |
| `--timeout-ms` | Navigation timeout, default `30000`; separate from the Job deadline. |
| `--no-full-page` | Capture only the viewport. Full-page capture is the default and is what the Job uses. |

Playwright launches Chromium headless with `--no-sandbox --disable-dev-shm-usage`, navigates with `wait_until="networkidle"` and closes the browser even on failure. The screenshot call requests PNG and checks for nonempty `bytes` (the real-browser test checks the PNG signature). The callback sends `name: "<id>.png"`, `screenshot_id`, raw base64 `data`, the original page in `url`, and `scene`, `website`, `viewport`, `scope`; it requires HTTP 200 and a JSON object. Success writes stdout JSON with `status: "ok"`, `screenshot_id`, `screenshot`, and exits 0. Runtime errors log and write stderr JSON with `status: "error"`, `screenshot_id`, `error`, and exit 1; invalid CLI syntax is handled by argparse (exit 2).

Argus builds a `batch/v1` Job named `capture-<id>` in `microservices` by default, with `app=capture` and `screenshot=<id>` labels on both Job and pod. The container uses `CAPTURE_IMAGE`, `ARGUS_SVC_URL` and `PYTHONUNBUFFERED=1`. It has `backoffLimit: 0`, `restartPolicy: Never`, `activeDeadlineSeconds` from settings (600 s default), `ttlSecondsAfterFinished: 600`, and the memory request/limit above. This is a one-shot worker, with no retry loop. The image uses `python:3.12-slim`, installs `libatomic1`, Python dependencies and `playwright install --with-deps chromium`; the entrypoint is `python -m capture`.

## Argus API and storage

These routes are internal to the cluster and have no Argus-side Cognito or API-key check; Hestia provides the separately gated browser API. `{id}` below is the `screenshot_id` path parameter.

| Method and path | Auth | Request, response and errors |
| --- | --- | --- |
| `GET /health` | Internal; none | `{"status":"ok","service":"argus"}`; not an upstream dependency check. |
| `POST /upload` | Internal; none; rate limited | `name`, `data`, `key` (optional Atlas subfolder), `url`, `scene`, `website`, `viewport`, `scope`, `screenshot_id`. Returns `ScreenshotRecord` (200). Nonempty `data` wins if both are provided; `url` then becomes `source_url`. With `screenshot_id`, the image updates or upserts that record and triggers suggestions; without it, a normal upload has no job or auto-review. URL-only creates a new ID and Job. A Job create error returns the reference with `capture_status: failed` and `capture_error` and attempts to persist the failure. 400 for missing data/nonblank URL or invalid base64, 429 for rate limit, 502 for Atlas upload failure. |
| `GET /screenshots` | Internal; none | `{items: ScreenshotRecord[]}`, newest first. One Clio scan with internal `limit: 200`, no pagination; `page` matches a case-insensitive substring of `source_url`, `viewport` is a case-insensitive exact match, and `since` compares `created_at` strings (use ISO timestamps). No Job lookup or suggestions in the list. |
| `GET /screenshots/{id}` | Internal; none | `ScreenshotRecord` with reconciled capture state; 404 if the screenshot is unavailable. |
| `GET /screenshots/{id}/capture-status` | Internal; none | `CaptureStatusResponse`: `screenshot_id`, `capture_status`, `capture_error`, `capture_job`, `scene`, `website`, `viewport`, `scope`, `url`, `source_url`; 404 if the screenshot is unavailable. |
| `GET /screenshots/{id}/suggestions` | Internal; none | `ScreenshotSuggestionsResponse`: same screen/capture context as capture-status plus `status`, `suggestions`, `error`, `warnings`, `standards_article`, `generated_at`. A stored review is normally `done` or `failed` (missing stored status defaults to `done`). Without a review it is `pending` during capture, otherwise `none`, with an empty list/warnings, null error/timestamp and `design-standards`. 404 if the screenshot is unavailable, not if the review alone is missing. |
| `DELETE /screenshots/{id}` | Internal; none | 404 if lookup fails; otherwise attempts Clio deletion and best-effort Atlas deletion, returning `{deleted: true}` even if cleanup logs an error. Does not delete the Job or the suggestion record. |

FastAPI also returns 422 for request schema mismatches. Argus's capture status and Hestia's review status are separate. For a URL submission, `pending` can advance to `running`, `done` or `failed`; a callback can move directly to `done`. While a record has a source URL and is `pending` or `running`, Argus reads the Job: active means `running`; no active or terminal signal leaves the state alone. For a failed, succeeded or missing Job, both `s3_key` and `url` on the record are evidence of upload and win (`done`, error cleared), including after a deadline failure. Without them, Argus marks `failed`, using the Job failure message/reason (e.g. `DeadlineExceeded`), `capture job completed without uploading an image`, or `capture job not found`. Kubernetes read errors are logged and leave the state unchanged. Already-terminal records are not reconciled on read; a later ID-linked upload can still set `done`.

| Clio app | Record shape |
| --- | --- |
| `screenshots` | `app`, `id`, `name`, `scene`, `website`, `viewport`, `scope`, `s3_key`, `url`, `source_url`, `created_at`, `capture_status`, `capture_error`, `capture_job`. API omits `app`; image/capture fields can be null or absent in storage. Existing screenshots need no backfill. |
| `screenshot-suggestions` | `app`, `id` (equal to screenshot ID), `screenshot_id`, `status`, `suggestions[]`, `suggestion_count`, `error`, `warnings`, `standards_article`, `model`, `generated_at`, `updated_at`, `created_at`. A repeat write replaces the result under the same ID, including timestamps. |
| Suggestion item | `title`, `description`, `severity` (`high`, `medium`, `low`; default `medium`), `component`, `standard`. Hestia normalizes before persistence; Argus also normalizes on read, dropping non-object entries and entries with neither a title nor a description. |

Argus sends base64 to Atlas `/upload` and builds `url` from Atlas `/bytes?name=…` and optional `key`; only the key and URL, not the image, go in Clio. For deletion, Argus derives `name` and optional `key` from the stored S3 key. Clio screenshot writes and patches are fail-soft: a successful upload response alone does not prove Clio persisted the record. A failed lookup can look like 404; a failed scan can look like an empty list.

## Hestia gateway and vision

### DashScope integration (COM-220)

COM-220 introduced `qwen-vl-max` as the configured default via the DashScope OpenAI-compatible vision API. The code at this ADR's baseline defaults to `qwen3-vl-plus`. The reviewed homelab manifest sets `qwen3.8-flash` and `120` seconds; deployment history records `qwen-vl-max` decommissioned on 2026-10-10 and `qwen3.8-max` exceeding the timeout. Change Hestia's env/model, not the request code, when switching models. There is no automatic retry or model failover; the fallback is a default model when configuration is empty and separate embedded standards when wiki lookup fails. The suggestion record stores the configured/default `model`.

| Client call (`vision_client.py`) | Contract |
| --- | --- |
| `analyze_image(data_url, prompt, *, timeout, model)` | Returns model text; first argument must be a nonblank string. |
| `analyze_image_bytes(image_bytes, prompt, *, mime_type="image/png", timeout, model)` | Requires nonempty bytes, encodes a base64 data URL and delegates. |
| `analyze_screenshot(image, prompt, *, timeout, model)` | Bytes delegate to the byte helper; `data:`, `http://`, and `https://` strings go straight to DashScope; other strings are screenshot IDs loaded via `screenshot_client.get_screenshot_image`. Alias `get_vision_insights`. |
| `analyze_image_safe`, `analyze_screenshot_safe` | Return `{ok, insight, error}` rather than raising. Aliases `safe_analyze_image` and `get_vision_insights_safe`, respectively. |

Prompt, timeout and model overrides are optional. The client sends `POST {DASHSCOPE_BASE_URL}/chat/completions` with Bearer `DASHSCOPE_API_KEY` and one `user` message containing `{"type":"image_url","image_url":{"url":"data:image/png;base64,..."}}` and a `text` part with the prompt. Model selection is explicit override, then settings, then `qwen3-vl-plus`. The 30 s default timeout can be configured or overridden; the effective value is clamped to 0.1–120 s and enforced with both HTTPX and `asyncio.wait_for` for the POST. It reads `choices[0].message.content` as a string or joins text parts. `VisionError` subclasses `UpstreamError` (`VisionClientError` and `DashScopeError` alias it). Missing credentials, invalid/empty inputs or timeout configuration, request timeout or HTTP failure, non-200, invalid JSON and malformed/empty completion content are error cases. `_redact` removes the configured key from provider text, surfaced errors and safe-wrapper output.

### Gateway contracts

`require_admin` uses a Cognito Bearer token and configured admin group (401 for missing/invalid token, 403 for non-admin; unconfigured Cognito permits local dev access, so keep it configured in production). `require_internal` checks `X-API-Key` against Hestia `API_KEY` and returns 401 if the key is missing, wrong or unconfigured.

| Method and path | Gate | Response and errors |
| --- | --- | --- |
| `POST /api/v1/screenshots` | Admin | Same upload fields as Argus except no `screenshot_id` in the request model. Returns `ScreenshotRecord`; upstream non-200 (including Argus 400/429) is mapped to 502. |
| `GET /api/v1/screenshots` | Admin | `page`, `viewport`, `since`; returns `{items: ScreenshotRecord[]}`. `UpstreamError` → 502. |
| `GET /api/v1/screenshots/{id}` | Admin | `ScreenshotRecord`; `UpstreamError` (including Argus 404) → 502. |
| `DELETE /api/v1/screenshots/{id}` | Admin | `{deleted: bool}`; `UpstreamError` → 404. |
| `GET /api/v1/screenshots/{id}/image` | Admin | Raw bytes served as `image/png`; `UpstreamError` → 404 (including missing image or non-200 image fetch). |
| `GET /api/v1/screenshots/{id}/suggestions` | Admin | Reads Clio directly, not Argus. `CaptureSuggestionsResponse` with `persisted: true`; 404 if no record, 502 for mapped Clio upstream errors. No capture context or `generated_at` in this response. |
| `POST /api/v1/screenshots/{id}/suggest` | Admin | On-demand generation and write; no request body. `DesignSuggestResponse`: `screenshot_id`, `standards_article`, `suggestions`, `warnings`. Does not expose persistence or status fields; an escaping `UpstreamError` → 502. |
| `POST /api/v1/internal/capture-suggestions` | Internal key | `{screenshot_id}` → `CaptureSuggestionsResponse`: `screenshot_id`, `status`, `suggestions`, `error`, `warnings`, `standards_article`, `persisted`, `persist_error`. 400 for blank ID; 502 for an exception escaping generation/response construction. A recorded generation failure normally returns 200 with `status: failed`. |

The mappings above apply to caught `UpstreamError`s, not every transport exception. FastAPI handles schema errors (422). There is no Hestia `/capture-status` proxy; use the screenshot record for admin-facing capture fields or Argus directly for operational reads.

### Suggestion generation and persistence

1. `design_suggest.py` fetches Athena `/wiki/design-standards`. An `UpstreamError` adds a warning and substitutes embedded hierarchy, spacing, contrast, readability, responsiveness and accessibility standards plus `SHARED_COMPONENT_LIBRARY`. An exception outside that fallback is handled as a generation failure by the persistence wrapper.
2. Look up the screenshot via Argus and fetch `url` (Atlas bytes) with a 60 s HTTPX timeout. Encode the result as `data:image/png;base64,…`. Prompt with `website`, `scene`, `viewport`, `scope` (fallback `screen`), wiki standards and the library (e.g. `Badge`, `Button`, `Card`, `PageHeader`).
3. Ask for only a JSON array of the five suggestion fields; the prompt requires a listed component name or empty string, a standard name or empty string, and bounded severity. The parser strips Markdown fences, accepts a JSON object containing a list as well as a direct array, drops unusable entries and defaults invalid severity to `medium`. Component membership is prompt guidance, not a server-side allowlist. Valid JSON with no supported items can be an empty successful review.
4. `capture_suggestions.py` marks generator exceptions and the first warning starting with `vision analysis failed`, `could not fetch screenshot image`, `screenshot has no image`, or `could not parse vision response` as `failed` with an `error`. Nonfatal warnings alone keep status `done`. Hestia attempts `POST /vimal/item` to Clio with a 10 s timeout; write failure sets `persisted: false` and `persist_error` without changing review status or deleting the screenshot.
5. `suggestion_trigger.py` uses `HESTIA_SVC_URL` and `HESTIA_API_KEY`, with a 120 s HTTPX timeout. Missing key skips and logs; unexpected response status or exception logs without failing the upload. A successful HTTP status does not prove suggestions were generated or persisted. The background task is not a durable queue.

## Admin UI (COM-223)

`/screenshots` renders `ScreenshotsPage` (UX Designer). It loads suggestions per screenshot ID after fetching the library on mount, filter changes, explicit refresh, and successful upload or deletion. `helios.ts` exports `listScreenshots`, `addScreenshot`, `deleteScreenshot`, `getScreenshotImage`, `getScreenshotSuggestions` (404 → `null`) and `suggestScreenshot`. The contracts use `ScreenshotRecord`, `ScreenshotInput`, `DesignSuggestion`, `DesignSuggestResponse`, and `CaptureSuggestionsResponse`.

Cards show scene/name, website, viewport, scope, source URL link, and an authenticated thumbnail via the Hestia image proxy. Badge tones are pending → warning, running → info, done → success, failed → danger; legacy records with an image and no status display done. Cards render capture errors, review warnings/errors, and suggestion severity, component, standard and description. Loading skeletons, empty-state guidance and errors/preview placeholders are separate. Stacked narrow layouts and wrapping rows support 375 px layouts; viewport shortcuts and links use `min-h-11` touch targets. The `tablet` / `390x844` UI tags are not extra Chromium viewport modes.

**Review** calls `suggestScreenshot` and updates the card from the on-demand response. **Create story**, **Send to PO**, and **Send to Oracle** use `createStory`, `createStoryFromInput`, and `focusOracle`; they are separate PO/Oracle integrations, not capture endpoints.

## Configuration and deployment

In the table, internal service URLs expand to `http://<service>.microservices.svc.cluster.local:8000`, and the service-account directory is `/var/run/secrets/kubernetes.io/serviceaccount`.

| Service | Environment | Default / purpose |
| --- | --- | --- |
| Argus | `ATLAS_SVC_URL`, `CLIO_SVC_URL`, `HESTIA_SVC_URL` | Internal Atlas, Clio, Hestia URLs. |
| Argus | `HESTIA_API_KEY` | Empty by default; homelab reads `hestia-secrets` / `api_key`. |
| Argus | `SERVICE_PORT` | Setting defaults to `8000`; the Dockerfile's Uvicorn command uses literal port `8000`. |
| Argus | `RATE_MAX`, `RATE_WINDOW_SECONDS` | `30`, `300`; process-local sliding window. |
| Argus | `CAPTURE_NAMESPACE`, `CAPTURE_IMAGE`, `CAPTURE_ACTIVE_DEADLINE_SECONDS` | `microservices`, `ghcr.io/vimalmenon/micro-army/capture:latest`, `600`. Homelab pins the capture image to full SHA `5fe5bf62c3df9414a966624c6f93e563a09ccc1a` in the reviewed manifest. |
| Argus | `ARGUS_SVC_URL` | Internal Argus URL passed to the Job. |
| Argus | `KUBERNETES_API`, `KUBERNETES_TOKEN_PATH`, `KUBERNETES_CA_PATH` | `https://kubernetes.default.svc`, service-account directory `token` and `ca.crt`. Uses mounted Bearer token and CA when available, otherwise system trust for TLS; missing/empty token is an error. |
| Hestia | `ARGUS_SVC_URL`, `CLIO_SVC_URL`, `ATHENA_SVC_URL` | Internal Argus, Clio, Athena URLs. |
| Hestia | `API_KEY` | Internal endpoint credential; empty by default; homelab uses `hestia-secrets` / `api_key`. |
| Hestia | `DASHSCOPE_API_KEY`, `DASHSCOPE_BASE_URL` | Empty key by default; homelab uses `llm-api-creds` / `DASHSCOPE_API_KEY`. URL defaults to `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`. |
| Hestia | `DASHSCOPE_VISION_MODEL`, `DASHSCOPE_VISION_TIMEOUT_SECONDS` | Code: `qwen3-vl-plus`, `30`; homelab: `qwen3.8-flash`, `120`. |
| Capture | `ARGUS_SVC_URL`; CLI flags above | Job supplies the callback URL in both env and CLI. No DashScope or Clio credentials. |

The ArgoCD app `argus` sources `homelab-army/services/argus`. Its deployment runs as ServiceAccount `argus`; Role and RoleBinding `argus-capture-jobs` grant `create`, `get`, `list`, `watch`, `delete` on `batch/jobs` in `microservices`. The code calls create/get and provides a delete helper, not a Job watch loop. Kustomize pins the Argus GHCR tag (`cb1988c` in the reviewed manifests); Hestia's deployment also pins its image. Argus still has a legacy `DASHSCOPE_BASE_URL` manifest entry; this pipeline's vision configuration belongs in Hestia. Manifest pins are not live cluster verification.

`micro-army/.github/workflows/build-argus.yml` tests shared code and Argus, then builds/pushes through the shared `service-build` action. `build-capture.yml` runs pytest, builds and pushes Linux arm64 on `ubuntu-24.04-arm` with Buildx (full SHA, short SHA, `latest`), then runs `test_real_browser.py` in the SHA-tagged image. The reviewed homelab ref has neither a standalone `services/capture` deployment nor those build workflow files.

## Failure modes and resilience

| Failure / state | Contract and what an admin can observe |
| --- | --- |
| Job create rejected; RBAC, token or Kubernetes error | URL submission can still return 200 with failed capture and an error; check Argus logs if the state write was unsuccessful. |
| Scheduling, image pull or active capture | Argus can return `pending` or `running` on a reconciled read. The admin list shows last persisted state and can lag; refresh is not a Job reconciliation trigger. |
| Bad URL, navigation timeout, OOM, callback failure, deadline | Worker exits or Job fails, no automatic restart/retry. Inspect Job/pod before TTL. A terminal Job without a stored image fails; an uploaded image wins on reconciliation. |
| Screenshot ID not found / no image yet | Argus detail/status/suggestions return 404 for missing screenshot; Hestia detail maps that to 502, and image returns 404 for missing screenshot or missing bytes via `UpstreamError`. The card shows a placeholder without a byte URL. |
| Athena `UpstreamError` | Embedded standards and library, warning shown; can still yield `done`. |
| Missing `HESTIA_API_KEY`, trigger timeout, or auth failure | Skip or log; capture stays intact. A missing review is Argus `pending`/`none` or Hestia 404 (client treats as absent). Try Review after resolving the cause. |
| Missing `DASHSCOPE_API_KEY`, image fetch failure, provider timeout/error, invalid model JSON | Generator warning or error becomes a stored `failed` review if Clio is reachable. Admin can see persisted error/warnings; capture stays independent. |
| Clio suggestion write fails | Generated output can still be returned; internal response reports `persisted: false`, `persist_error`. Later reads may find no review or the previous one. |
| Clio screenshot write/scan fails or Atlas cleanup fails | Screenshot upload can return an in-memory record, and list can return empty. Deletes attempt both stores without a transaction. Inspect logs and stored records before retrying. |

## Security and operations

- Keep Argus internal and Hestia's Cognito admin configuration enabled. Do not expose the unauthenticated callback or Clio/Atlas internals to browsers. Put credentials in the referenced secrets; never hard-code or log them. Vision redacts the provider key; screenshot content and prompt metadata still leave the cluster for DashScope. Capture only material approved for that use.
- URL syntax checks are not SSRF protection: a Job can navigate to arbitrary HTTP(S) targets, including internal destinations if reachable, and Chromium follows navigation and loads subresources. Admin gating and per-IP rates do not isolate browser egress. Keep this a trusted-admin feature; consider restrictive Job egress and destination/redirect checks before expanding access.
- The upload window is in-memory and trusts the first `X-Forwarded-For` entry if present, else the connection IP. It is not a cluster-wide user quota or a concurrency cap. Base64 expands the payload and image paths buffer bytes; the capture path does not define a dedicated max image size. Bound work with the Job resources/deadline, navigation timeout, 30 s worker callback/Atlas timeouts, image fetch timeouts and the vision deadline; do not assume upstream provider/storage size limits from this ADR.
- Correlate on `screenshot_id` and `capture-<id>` across Job JSON output and service logs. Argus exposes `/metrics` via shared middleware and homelab scrapes it with a ServiceMonitor; Argus/Hestia propagate correlation IDs on their shared-header client calls, not on every hop. The Job helper trims IDs and validates names for GET/DELETE paths using `[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?`; it rejects rather than sanitizes invalid names. `delete_capture_job` exists but screenshot DELETE does not call it. Collect Job logs/events before the 600 s post-finish TTL removes them.

## Story traceability

| Story | Title / outcome | Implementation and API touched | Test evidence |
| --- | --- | --- | --- |
| COM-217 | Switch Argus to a Playwright/Chromium arm64 base image; superseded | Argus Dockerfile, not a new API; `b27da52` (#101). COM-649 reverted to slim and dropped Playwright (`39e3d3d`, #103); COM-218/COM-219 put capture outside Argus. | Replacement browser verification in `test_real_browser.py` and arm64 CI. |
| COM-218 | Add Kubernetes Job capture image and client | Capture CLI, `capture_jobs.py`, build workflows; worker calls existing Argus `/upload`. `6de26ee` (#845), `f388aa2` (#847), `e45dd72` (#848), `48c743b` (#849); deploy RBAC in `vimalmenon/homelab-army#332`. | `test_capture.py`, `test_real_browser.py`, `test_capture_jobs.py`. |
| COM-219 | Auto-create capture Jobs for URL references and link captured images | Argus `/upload`, detail reconciliation and Clio update/upsert. `5fe5bf6` (#850), capture pin in `vimalmenon/homelab-army#333`. | `test_auto_capture.py`, `test_upload.py`. |
| COM-220 | Integrate qwen-vl-max DashScope vision client | Hestia vision client/settings; outbound `/chat/completions`, no new public route. `d2cb49b` (#846); current code default changed in `becab9d` (#857). | `test_vision_client.py`. |
| COM-221 | Persist suggestions per capture and trigger after upload | Argus upload background task; Hestia internal generation, admin suggestion read and on-demand write. `05c3abe` (#851). | `test_suggestion_trigger.py`, `test_capture_suggestions.py`, `test_capture_suggestions_routes.py`, `test_design_suggest.py`. |
| COM-222 | Expose capture status and persisted UI/UX suggestions | Argus `GET /screenshots/{id}/capture-status` and `/suggestions`, preserve list envelope. `ed4f048` (#852). | `test_argus_api_endpoints.py`, `test_auto_capture.py`. |
| COM-223 | Show capture status, thumbnails and persisted UX suggestions | Hestia screenshot responses retain capture fields (`02f7cf6`, #853); admin `/screenshots` uses Hestia list, image, suggestions and review APIs (`3218bb2`, vimalmenon/web#595). | `ScreenshotsPage.test.tsx`, `test_screenshot_client.py`, `test_capture_suggestions_routes.py`. |
| COM-7636 | Raise capture deadline and reconcile uploaded deadline failures | `86eef50` (#854): `CAPTURE_ACTIVE_DEADLINE_SECONDS` defaults to 600; uploaded image wins on detail/status reconciliation. | `test_capture_jobs.py`, `test_auto_capture.py`. |

For parallel changes, keep the boundary fixtures stable: capture/platform can work against the Job spec and callback JSON (COM-218/COM-219); vision/persistence can work against a stub screenshot and the internal trigger/Clio record (COM-220/COM-221); API and admin can work against recorded pending, done and failed responses (COM-222/COM-223). Coordinate changes to `screenshot_id`, capture fields or review envelopes before changing either side of those interfaces.

## Testing strategy

Run the first four commands from the `micro-army` root with each service's dependencies installed in its own Python environment. Run the last from the web repo root with admin dependencies installed. These are maintainer commands, not required for an ADR-only change.

```sh
(cd services/capture && PYTHONPATH=src python -m pytest tests/test_capture.py -q)
(cd services/argus && PYTHONPATH=src:../.. python -m pytest \
  tests/test_auto_capture.py tests/test_argus_api_endpoints.py \
  tests/test_capture_jobs.py tests/test_upload.py tests/test_suggestion_trigger.py -q)
(cd services/hestia && PYTHONPATH=src:../.. python -m pytest \
  tests/test_vision_client.py tests/test_capture_suggestions.py \
  tests/test_capture_suggestions_routes.py tests/test_design_suggest.py \
  tests/test_screenshot_client.py -q)
(cd services/capture && CAPTURE_REAL_BROWSER=1 PYTHONPATH=src \
  python -m pytest tests/test_real_browser.py -q)
npm --prefix apps/admin test -- src/pages/ScreenshotsPage.test.tsx
```

The opt-in test needs installed Playwright Chromium and browser dependencies; CI runs it inside the built arm64 image against a loopback HTTP fixture. For unit/contract changes, follow existing mocks: stub Playwright and the callback HTTP client; stub Job create/get and inject Job status fixtures; mock Atlas upload/bytes and Clio read/write responses with `AsyncMock`/HTTPX responses; mock Athena `get_article` and DashScope completions and timeouts. Cover same-ID update, terminal Jobs with and without images, missing versus failed reviews, fail-soft writes, auth and response field mapping, and admin loading/empty/error paths without requiring live upstreams.

## Onboarding and debugging

Start at Argus `main.py` for the upload branches, `capture_jobs.py` for the worker contract, Hestia `design_suggest.py` for the prompt and `capture_suggestions.py` for review status/storage. To change a screen tag or API field, follow the capture flags and callback, Argus models/store, Hestia models/proxy, and admin types/rendering; test the contract boundary you changed. Code markers are unrelated to this screenshot flow. To change models, edit Hestia env and confirm the persisted `model` on a new review. For a new endpoint, pick the correct gate first and test the actual route's errors and envelope.

For an authorized test environment, set `HESTIA_URL` and `ADMIN_TOKEN` outside the snippet. Submit a test URL, then use its returned `id` as `SCREENSHOT_ID`. To exercise the upload-only branch, send `name` and raw base64 `data` instead of `url`. Use `ARGUS_URL` and `CLIO_URL` from a trusted network or an authorized local port-forward; no keys are needed on those internal routes.

```sh
curl -fsS "$HESTIA_URL/api/v1/screenshots" \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com/","scene":"Example","website":"admin","viewport":"desktop","scope":"screen"}'
curl -fsS "$ARGUS_URL/screenshots/$SCREENSHOT_ID/capture-status"
curl -fsS "$ARGUS_URL/screenshots/$SCREENSHOT_ID/suggestions"
curl -fsS "$CLIO_URL/vimal/item/screenshots?id=$SCREENSHOT_ID"
curl -fsS "$CLIO_URL/vimal/item/screenshot-suggestions?id=$SCREENSHOT_ID"
curl -fsS -X POST "$HESTIA_URL/api/v1/screenshots/$SCREENSHOT_ID/suggest" \
  -H "Authorization: Bearer $ADMIN_TOKEN"
```

| Symptom | Inspect first |
| --- | --- |
| Pending or failed capture | `kubectl -n microservices describe job "capture-$SCREENSHOT_ID"` and `kubectl -n microservices logs "job/capture-$SCREENSHOT_ID"`; compare Argus capture-status with the Clio screenshot. |
| No Job or pull error | Argus deployment image/env and `CAPTURE_IMAGE` tag, namespace, `argus` ServiceAccount and `argus-capture-jobs` Role/RoleBinding. A missing Job may already have aged out. |
| Image done, no review | Hestia and Argus logs by screenshot ID, key references (not values), Clio suggestion record, and Hestia model/timeout env. Use on-demand Review after fixing the dependency. |
| Broken preview or mismatched ID | Compare Clio `id`, Argus `url`/`s3_key`, Atlas response and the Hestia image endpoint. `source_url` is the target page, not the image. |

## Open questions

- **Provider lifecycle:** Keep the OpenAI-compatible request and model selection separate; define a smoke/rollout check for model changes and tune trigger versus provider time budgets.
- **Capacity and isolation:** Measure concurrent Chromium memory and queueing before raising throughput; consider per-user limits, shared quotas, dedicated egress controls and authenticated callbacks. The current upload window is not a scheduler.
- **Delivery and idempotency:** URL submissions make new IDs; callback and review writes share a stable ID but do not deduplicate execution. A repeat review or overlapping write can overwrite a previous result. Consider durable trigger/retry with explicit idempotency and retention if this becomes a reliability issue.
- **Data evolution:** No schema migration is required for the additive fields at this baseline. If review history, capture cancellation or coordinated cleanup becomes necessary, define that contract before changing current same-ID replacement and best-effort deletion behavior.

## Source map

| Area | References |
| --- | --- |
| Architecture | [Service overview](../architecture.md) |
| Worker and CI | [`capture.py`](../../services/capture/src/capture.py), [Dockerfile](../../services/capture/Dockerfile), [capture tests](../../services/capture/tests), [`build-capture.yml`](../../.github/workflows/build-capture.yml), [`build-argus.yml`](../../.github/workflows/build-argus.yml) |
| Argus | [`main.py`](../../services/argus/src/main.py), [`models.py`](../../services/argus/src/models.py), [`store.py`](../../services/argus/src/store.py), [`config.py`](../../services/argus/src/config.py), [`capture_jobs.py`](../../services/argus/src/capture_jobs.py), [`suggestion_trigger.py`](../../services/argus/src/suggestion_trigger.py), [`atlas_client.py`](../../services/argus/src/atlas_client.py), [tests](../../services/argus/tests) |
| Hestia | [`main.py`](../../services/hestia/src/main.py), [`sophia_models.py`](../../services/hestia/src/sophia_models.py), [`config.py`](../../services/hestia/src/config.py), [`vision_client.py`](../../services/hestia/src/vision_client.py), [`design_suggest.py`](../../services/hestia/src/design_suggest.py), [`capture_suggestions.py`](../../services/hestia/src/capture_suggestions.py), [`screenshot_client.py`](../../services/hestia/src/screenshot_client.py), [tests](../../services/hestia/tests) |
| Admin | `vimalmenon/web`: `apps/admin/src/pages/ScreenshotsPage.tsx`, `apps/admin/src/pages/ScreenshotsPage.test.tsx`, `apps/admin/src/lib/helios.ts` |
| Cluster | `vimalmenon/homelab-army`: `apps/argus.yaml`, `services/argus/{deployment,rbac,kustomization,servicemonitor}.yaml`, `services/hestia/deployment.yaml`; model rollout commits `8f84432` and `b73af67` |
| Story and PR history | See the traceability table for implementation commits and PRs; the benchmark figures above are attributed to the COM-631 story context. |

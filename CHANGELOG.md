# Changelog

All notable changes to this project are documented here.

## 1.6.0 — 2026-12-08

- Support mandatory upload malware scanning. When `/v1/uploads/policy` reports
  `scan_required`, `jobs.create` submits only cleared sources: local files upload to
  private quarantine and wait for the scan, HTTP(S) and older owned `gs://` inputs are
  imported with `uploads.import_source`, quarantine URIs are awaited, and audiogram
  artwork/captions receive the same treatment. Blocked files raise `ValidationError`
  with code `upload_blocked`; no pending or blocked file is ever submitted. New:
  `uploads.scan_required`, `uploads.admit_source`, `uploads.import_source`,
  `uploads.wait_for_scan`.
- Add paid file-inspection quotes, private uploads, job submission, cancellation,
  report parsing, signed derivative links and authenticated evidence ZIP downloads.
- Add typed inspection results and fail-closed backend format/coverage policies,
  including archive-entry validation and derivative lineage checks.
- Expose inspection quote/billing snapshots separately from transformation billing.
- Document coverage, JPEG/MPF re-encoding and seven-day retention; synchronize the
  gateway contract and add shared Node/Python policy regression fixtures.

## 1.5.0 — 2026-09-21

- Add per-job webhook opt-out with unchanged default delivery, billing, and retention.
- Expose the saved delivery policy on job polling responses.
- Document hosted localhost development and restart-safe upload/submission retries.

## 1.4.0 — 2026-09-13

- Add typed assisted clipping options and candidate-report retrieval for analyze,
  review, and render workflows using the existing engine presets.
- Preserve optional empty-analysis reasons while validating reusable plans and
  accepting older reports that omit the reason.
- Document caption-free manual clips, optional supplied transcripts, source-time
  caption reuse, empty results, and current release/deployment prerequisites.
- Refresh the public OpenAPI/conformance snapshots for the clipping contract.

## 1.3.0 - 2026-08-31

- Add typed `privacy_redaction` controls for the Premium still-image Preview; video and
  animated-image redaction remain unavailable and are rejected by the gateway and engine.
- Document the stable public privacy-report boundary: detector categories and outcomes,
  ZIP-relative paths, and no vendor/model or private infrastructure metadata.
- Document and preserve the bounded Audiogram composition controls, caption-free poster,
  and complete bundle inventory.
- Add typed `jobs.get_code_detections()` access for `code_detect_v1` reports.
- Add typed `jobs.get_compatibility_report()` access to the versioned
  `compatibility_report_v1` sidecar.
- Document and regression-test direct `contact_sheet_v1` request mappings for numbered
  composite sheets and timestamp metadata.
- Add typed Hosted Sticker Runtime collection management, collection-bound catalog,
  search, typeahead, stable metadata, signed asset resolution, and usage APIs.
- Add short-lived scoped client-token issuance and bearer-authenticated runtime reads
  while retaining workspace API keys as the default trusted-server credential.
- Refresh the vendored public OpenAPI and conformance snapshots from the current
  gateway contract.

## 1.2.0 - 2026-08-19

- Add `media.recipes` management for immutable account-scoped hosted recipes.
- Accept `recipe` and pinned `name@version` references in `jobs.create()` while rejecting
  inline processing overrides.
- Preserve the resolved recipe acknowledgement on create receipts and polling details.
- Pin recipe built-ins, mutation roles, resolution ordering, and public routes in the
  shared gateway conformance fixture.

## 1.1.1 - 2026-08-18

- Preserve the gateway's ordered `public_presets` list as `public_presets` instead
  of requiring clients to infer public availability from the broader preset catalog.

## 1.1.0 - 2026-08-18

- Expose the complete typed gateway capability catalog through
  `media.capabilities.retrieve()`.
- Include accepted source kinds, output artifacts, base tiers, optional feature metadata,
  and the six frozen aliases.
- Preserve additive capability fields under the stable 1.x compatibility policy.

## 1.0.0 - 2026-08-16

- Declare the documented synchronous SDK surface production/stable under semantic
  versioning and publish the matching PyPI classifier.
- Add Python 3.14 to the supported CI and package-classifier matrix.
- Freeze canonical source serialization, output aliases, terminal states, typed errors,
  invocation-safe retries, and polling/webhook ZIP-bundle semantics as the v1 contract.

## 0.2.5 - 2026-08-16

- Protect every `jobs.create()` invocation with one opaque generated UUID when the caller
  omits `idempotency_key`, reusing it only for that call's bounded transport retries.
- Retry a typed idempotency-in-progress `409` during keyed submission while keeping a
  different-body `422` conflict terminal.
- Preserve explicit stable keys for durable business-level deduplication across calls.

## 0.2.4 - 2026-08-16

- Vendor only the filtered public OpenAPI surface in repository conformance fixtures.
- Remove private upstream repository naming from public maintenance documentation.

## 0.2.3 - 2026-08-16

- Surface gateway-owned `code`, `retryable`, and `request_id` fields on API errors.
- Preserve normalized `details` separately from the complete legacy-compatible response body.
- Pin request correlation and error classification in the shared conformance fixture.

## 0.2.2 - 2026-08-16

- Send canonical `source` for both scalar and batch job submissions; legacy `file_url`
  acceptance remains a gateway compatibility concern.
- Add a checked-in gateway OpenAPI/conformance snapshot with deterministic sync and CI
  drift checks.
- Treat batch `PARTIAL` as terminal when polling with `job.wait()`.

## 0.2.1 - 2026-08-16

- Send canonical `source` for every batch item while retaining transparent local uploads.
- Document the batch input surface and canonical ZIP bundle workflow.

## 0.2.0 - 2026-08-16

- Add typed support for the six frozen output aliases.
- Expose gateway-resolved output tuples and the required tier on job receipts.
- Expose the live output-alias catalog through capabilities.

## 0.1.1 - 2026-08-15

- Correct the public package status after the initial trusted-publishing release.

## 0.1.0 - 2026-08-15

- Add the synchronous `MediaRuntime` client with jobs, uploads, capabilities, and
  account watermark-logo resources.
- Add local-file uploads through signed targets without forwarding API credentials.
- Add bounded retries for safe requests and caller-keyed job submissions.
- Add exact-byte webhook verification and optional Flask, FastAPI, and Django adapters.
- Ship inline typing and support Python 3.10 through 3.13.

# File inspection and application policy

File inspection uses paid Standard/Premium plans and the authenticated jobs API.
The API returns evidence. Decide which detected formats and checks your application
requires on your backend. File inspection and content moderation are separate.

```python
import os
from pathlib import Path
from mediaruntime import MediaRuntime, evaluate_file_report

source = Path("./upload.zip")
with MediaRuntime(api_key=os.environ["MEDIARUNTIME_API_KEY"]) as client:
    security = dict(
        enabled=True, tier="premium", deep_validation=True, max_input_bytes=source.stat().st_size
    )
    quote = client.jobs.estimate_security(security)
    # Review the maximum and billing terms before submitting a paid job.
    job = client.jobs.create(
        source=source,
        outputs=[],
        idempotency_key="inspection-upload-001",
        security={
            **security,
            "pricing_version": quote.pricing_version,
            "max_charge_cents": quote.quoted_amount_cents,
        },
    )
    details = job.wait()  # Returns terminal details, including failed jobs.
    result = client.jobs.get_security_report(job.id)
    decision = evaluate_file_report(
        result,
        allowed_formats=["zip"],
        archive_entry_formats=["png", "jpg"],
        require_deep_validation=True,
    )
    if not decision.accepted:
        print(decision.reasons)
    Path("./inspection-results.zip").write_bytes(client.jobs.get_security_bundle(job.id))
```

Use a unique business idempotency key per logical submission and reuse it only
when retrying that same submission after an ambiguous response. The SDK uploads
local files with `security_inspection: true` into private quarantine. These files
do not become reusable input-bucket uploads. HTTPS and authorized `gs://` sources
can also be passed directly. Quotes do not download or parse media. Size limits
are enforced on the actual received bytes, not trusted filename/MIME declarations.

`SecurityOptions` supplies optional type hints for the snake_case `security`
mapping. `InspectionQuote` and `SecurityReportResult` expose typed attributes;
`result.report` is a validated `SecurityReport` mapping using API snake_case keys.
Unknown versions and malformed evidence raise `ValidationError` when fetched.
`evaluate_file_report` also accepts a raw envelope/report mapping and returns a
rejection for malformed or unknown evidence. Never evaluate reports supplied by an
untrusted client in place of retrieving the owned report from the API.

The policy helper requires complete inspection, valid structure and complete
malware coverage by default. `jpg/jpeg`, `m4a/mp4`, `mkv/matroska` and `wave/wav`
are format aliases. A detected format is not inferred from the filename.
Use `archive_entry_formats` for ZIP entry policies; this requires complete,
untruncated per-entry evidence. `require_deep_validation=True` accepts complete
`zip_entries` aggregation for ZIPs and `full_decode` for supported contained media.
`max_scan_age_seconds` can reject old reports. Malformed archives and known threat
findings are rejected, even if the top-level malware result says no threat detected.

`COMPLETED` is a job status, not a safety verdict. A pending report is not acceptable.
`no_threat_detected` with `antivirus_partial` and `complete: false` means incomplete
malware coverage. `not_validated` does not claim a successful decode. ZIP
`entries_inspected` is the legacy count of attempted entries; new reports add
`entries_attempted` and `entries_fully_inspected`. Fully inspected is not the same
as safe: completed checks can find corruption. Diagnostic codes, chunk/marker
fields, byte offsets and safe messages remain available in `report['findings']`.
For example, `archive_crc_mismatch` differs from `archive_decompression_failed`.

## Re-encoding and processing

Premium `deep_validation=True` supports bounded decoding. Opt-in
`sanitization='png'` or `'jpeg'` in inspection-only mode re-encodes supported still
JPEG/PNG/WebP inputs. Bounded JPEG/MPF validates all indexed images and produces
only the primary image in the derivative (up to 16 indexed images, 40 million
pixels each and 256 million pixels total). Animated/other multi-image formats do
not inherit that support. Orientation is applied, metadata/attachments are removed,
and the new RGB image is independently inspected; alpha is not preserved. The
original is unchanged. The derivative ceiling is **16 MiB**.

Use `require_sanitized_derivative=True` to require verified source-hash lineage and
completed reinspection. `get_security_derivative(job.id)` returns a typed
`SecurityDerivative` with `download_url` and `expires_in_seconds`. Unsupported
formats and failed prerequisites produce no derivative; read the specific reason
rather than treating all skipped re-encodings as unsupported formats.

To inspect before transformation, use `security={'enabled': True, 'mode': 'enforce',
...}` and transformation outputs such as `['image.web']`. The platform must admit
the immutable inspected bytes before processing; SDK policy cannot bypass it.
Processing has a separate estimate/reservation and charge. Batch, recipes,
moderation, watermark, audiogram and sanitization combinations are unsupported in
this lane. `details.inspection_quote`, `details.inspection_billing` and
`details.security` expose inspection snapshots separately from `details.billing`.

## Billing, cancellation and retention

Inspection reserves the quoted maximum and settles actual input bytes. Completed
negative findings and documented content limits are billable, including incomplete
coverage. Provider/ingest failures release the reservation. For inspection-v2,
explicitly unsupported sanitization uses `quote.unsupported_sanitization_rate`;
this does not waive charges for every incomplete result. Never silently change the
accepted quote. There is no free tier or automatic upgrade.
`cancel_security_inspection(job.id)` cancels an unsettled inspection; it does not
undo settlement or cancel subsequent processing.

Reports and re-encoded files are retained for **seven days**. Download needed
results before expiry. Abandoned uploads expire after **24 hours**; quarantine is
cleaned after completion with active-job protections. The authenticated evidence
ZIP contains JSON and any verified derivative, never the original input. A signed
derivative URL expires within five minutes; fetch a fresh URL while retained.
Missing/foreign reports return 404, expired results 410. A pending bundle can return
409 and temporary capacity limits 503. SDK methods preserve these API errors.

See the [API guide](https://mediaruntime.com/en/docs#file-inspection) for coverage,
current tariffs and endpoint details. Keep API keys and signed links out of logs.

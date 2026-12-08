"""Versioned inspection evidence and backend application policy.

API evidence is deliberately separate from an application's acceptance decision.
Unknown versions, malformed evidence and incomplete required checks fail closed.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, NoReturn, TypedDict, cast

from .errors import ValidationError

MAX_INPUT_BYTES = 512 * 1024 * 1024
MAX_DERIVATIVE_BYTES = 16 * 1024 * 1024
CHECK_NAMES = (
    "identification",
    "malware",
    "structure",
    "deep_validation",
    "archive",
    "sanitization",
)


class SecurityOptions(TypedDict, total=False):
    enabled: bool
    profile: Literal["file_inspection_v1"]
    mode: Literal["inspect", "enforce"]
    tier: Literal["standard", "premium"]
    max_input_bytes: int
    deep_validation: bool
    sanitization: Literal["png", "jpeg"]
    supplied_filename: str
    declared_mime: str
    pricing_version: str
    max_charge_cents: int


class InspectionCheck(TypedDict):
    requested: bool
    status: Literal["completed", "error", "unsupported", "not_run"]
    result: str | None
    reason: str
    coverage: str
    complete: bool


class SecurityReport(TypedDict):
    report_version: Literal["1"]
    inspection_status: Literal["complete", "incomplete"]
    profile: dict[str, Any]
    attempt_id: str
    started_at: int
    completed_at: int
    file: dict[str, Any] | None
    scanner: dict[str, Any] | None
    checks: dict[str, InspectionCheck]
    archive: dict[str, Any] | None
    sanitization: dict[str, Any] | None
    findings: list[dict[str, Any]]
    findings_truncated: bool


@dataclass(frozen=True, slots=True)
class InspectionQuote:
    pricing_version: str
    profile: dict[str, Any]
    currency: Literal["USD"]
    unit_bytes: int
    base_cents: int
    unit_rate_cents: int
    max_input_bytes: int
    quoted_amount_cents: int
    limits: dict[str, int]
    unsupported_sanitization_rate: dict[str, int] | None = None


@dataclass(frozen=True, slots=True)
class SecurityReportResult:
    job_id: str
    status: Literal["pending", "available"]
    report: SecurityReport | None


@dataclass(frozen=True, slots=True)
class SecurityDerivative:
    download_url: str
    expires_in_seconds: int


@dataclass(frozen=True, slots=True)
class FileReportDecision:
    accepted: bool
    reasons: list[str]


def _invalid() -> NoReturn:
    # Do not echo source URLs, filenames or attacker-controlled report text.
    raise ValidationError(
        "Invalid file inspection response",
        status=502,
        code="invalid_security_report",
        field="security",
    )


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(k, str) for k in value):
        _invalid()
    return dict(value)


def _text(value: Any, maximum: int = 128) -> str:
    if not isinstance(value, str) or len(value) > maximum:
        _invalid()
    return value


def _integer(value: Any, maximum: int = 2**53 - 1, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        _invalid()
    return int(value)


def _boolean(value: Any) -> bool:
    if type(value) is not bool:
        _invalid()
    return bool(value)


def _pattern(value: Any, pattern: str) -> str:
    if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
        _invalid()
    return value


def _digest(value: Any) -> str:
    return _pattern(value, r"[a-f0-9]{64}")


def _code(value: Any) -> str:
    return _pattern(value, r"[a-z][a-z0-9_]{0,63}")


def _profile(value: Any) -> dict[str, Any]:
    p = _object(value)
    if (
        p.get("id") != "file_inspection_v1"
        or p.get("version") != "1"
        or p.get("tier") not in ("standard", "premium")
        or p.get("sanitization") not in (None, "png", "jpeg")
    ):
        _invalid()
    return {
        "id": p["id"],
        "version": p["version"],
        "tier": p["tier"],
        "deep_validation": _boolean(p.get("deep_validation")),
        "sanitization": p.get("sanitization"),
    }


def _checks(value: Any) -> dict[str, InspectionCheck]:
    data = _object(value)
    result: dict[str, InspectionCheck] = {}
    for name in CHECK_NAMES:
        c = _object(data.get(name))
        if c.get("status") not in ("completed", "error", "unsupported", "not_run"):
            _invalid()
        result[name] = {
            "requested": _boolean(c.get("requested")),
            "status": c["status"],
            "result": None if c.get("result") is None else _code(c["result"]),
            "reason": _code(c.get("reason")),
            "coverage": _code(c.get("coverage")),
            "complete": _boolean(c.get("complete")),
        }
    return result


def serialize_security(options: Mapping[str, Any]) -> dict[str, Any]:
    allowed = set(SecurityOptions.__annotations__)
    if (
        not isinstance(options, Mapping)
        or set(options) - allowed
        or type(options.get("enabled")) is not bool
    ):
        raise ValidationError("Invalid security options", status=400, field="security")
    data = dict(options)
    try:
        for name, choices in {
            "profile": ("file_inspection_v1",),
            "mode": ("inspect", "enforce"),
            "tier": ("standard", "premium"),
            "sanitization": ("png", "jpeg"),
        }.items():
            if name in data and data[name] not in choices:
                _invalid()
        if "deep_validation" in data:
            _boolean(data["deep_validation"])
        for name, maximum in {
            "max_input_bytes": MAX_INPUT_BYTES,
            "max_charge_cents": 10_000_000,
        }.items():
            if name in data:
                _integer(data[name], maximum, 1)
        if "pricing_version" in data:
            _pattern(data["pricing_version"], r"[A-Za-z0-9_.-]{1,64}")
        if "declared_mime" in data:
            _pattern(_text(data["declared_mime"], 96), r"[a-zA-Z0-9.+-]+/[a-zA-Z0-9.+-]+")
        if "supplied_filename" in data:
            _pattern(_text(data["supplied_filename"]), r"[^\x00-\x1f\x7f/\\]*")
    except ValidationError as error:
        raise ValidationError(
            "Invalid inspection options or quote binding", status=400, field="security"
        ) from error
    if data.get("enabled") and (
        (
            data.get("tier") == "standard"
            and (data.get("deep_validation") or data.get("sanitization"))
        )
        or (
            data.get("sanitization")
            and (data.get("deep_validation") is not True or data.get("mode") == "enforce")
        )
    ):
        raise ValidationError(
            "Invalid inspection tier or sanitization combination", status=400, field="security"
        )
    return data


def parse_inspection_quote(value: Any) -> InspectionQuote:
    q = _object(value)
    if q.get("currency") != "USD":
        _invalid()
    numbers = {
        k: _integer(q.get(k), minimum=1)
        for k in (
            "unit_bytes",
            "base_cents",
            "unit_rate_cents",
            "max_input_bytes",
            "quoted_amount_cents",
        )
    }
    _integer(numbers["max_input_bytes"], MAX_INPUT_BYTES, 1)
    _integer(numbers["quoted_amount_cents"], 10_000_000, 1)
    fallback = None
    if q.get("unsupported_sanitization_rate") is not None:
        raw = _object(q["unsupported_sanitization_rate"])
        fallback = {
            k: _integer(raw.get(k), minimum=1)
            for k in ("unit_bytes", "base_cents", "unit_rate_cents")
        }
        if fallback["unit_bytes"] != numbers["unit_bytes"] or any(
            fallback[k] > numbers[k] for k in ("base_cents", "unit_rate_cents")
        ):
            _invalid()
    return InspectionQuote(
        pricing_version=_text(q.get("pricing_version"), 64),
        profile=_profile(q.get("profile")),
        currency="USD",
        **numbers,
        limits={_code(k): _integer(v) for k, v in _object(q.get("limits")).items()},
        unsupported_sanitization_rate=fallback,
    )


def parse_security_report(value: Any) -> SecurityReportResult:
    envelope = _object(value)
    job_id = _text(envelope.get("job_id"))
    if envelope.get("status") == "pending" and envelope.get("report") is None:
        return SecurityReportResult(job_id, "pending", None)
    if envelope.get("status") != "available":
        _invalid()
    r = _object(envelope.get("report"))
    if r.get("report_version") != "1" or r.get("inspection_status") not in (
        "complete",
        "incomplete",
    ):
        _invalid()
    file = None
    if r.get("file") is not None:
        f = _object(r["file"])
        file = {
            "size_bytes": _integer(f.get("size_bytes"), MAX_INPUT_BYTES),
            "sha256": _digest(f.get("sha256")),
            "detected_format": _code(f.get("detected_format")),
            "detected_mime": _text(f.get("detected_mime"), 96),
            "ambiguous": _boolean(f.get("ambiguous")),
            "declarations_untrusted": True,
            "supplied_filename": None
            if f.get("supplied_filename") is None
            else _text(f["supplied_filename"]),
            "declared_mime": None
            if f.get("declared_mime") is None
            else _text(f["declared_mime"], 96),
        }
    scanner = None
    if r.get("scanner") is not None:
        s = _object(r["scanner"])
        if s.get("engine") != "ClamAV":
            _invalid()
        scanner = {
            "engine": "ClamAV",
            "version": _text(s.get("version"), 24),
            "database_sha256": _digest(s.get("database_sha256")),
            **{
                k: _integer(s.get(k))
                for k in (
                    "database_version",
                    "database_built_at",
                    "max_file_bytes",
                    "max_scan_bytes",
                )
            },
        }
    archive: dict[str, Any] | None = None
    if r.get("archive") is not None:
        a = _object(r["archive"])
        if not isinstance(a.get("entries"), list) or len(a["entries"]) > 32:
            _invalid()
        entries = []
        for raw in a["entries"]:
            e = _object(raw)
            entries.append(
                {
                    "index": _integer(e.get("index")),
                    "depth": _integer(e.get("depth"), 2),
                    "name": _text(e.get("name")),
                    "compressed_bytes": _integer(e.get("compressed_bytes")),
                    "expanded_bytes": _integer(e.get("expanded_bytes")),
                    "detected_format": _code(e.get("detected_format")),
                    "encrypted": _boolean(e.get("encrypted")),
                    "checks": _checks(e.get("checks")),
                }
            )
        archive = {
            k: _integer(a.get(k)) for k in ("entries_total", "entries_inspected", "expanded_bytes")
        }
        archive.update(
            {
                "entries_complete": _boolean(a.get("entries_complete")),
                "entries_truncated": _boolean(a.get("entries_truncated")),
                "entries": entries,
            }
        )
        for key in ("entries_attempted", "entries_fully_inspected"):
            if a.get(key) is not None:
                archive[key] = _integer(a[key])
    derivative = None
    if r.get("sanitization") is not None:
        d = _object(r["sanitization"])
        if (
            d.get("recipe") != "image_reencode_v1"
            or d.get("format") not in ("png", "jpeg")
            or d.get("metadata_removed") is not True
            or d.get("reinspection_completed") is not True
        ):
            _invalid()
        derivative = {
            "recipe": "image_reencode_v1",
            "format": d["format"],
            "source_sha256": _digest(d.get("source_sha256")),
            "sha256": _digest(d.get("sha256")),
            "size_bytes": _integer(d.get("size_bytes"), MAX_DERIVATIVE_BYTES, 1),
            "metadata_removed": True,
            "reinspection_completed": True,
        }
    if not isinstance(r.get("findings"), list) or len(r["findings"]) > 64:
        _invalid()
    findings = []
    for raw in r["findings"]:
        f = _object(raw)
        finding: dict[str, Any] = {
            "code": _code(f.get("code")),
            "check": _code(f.get("check")),
            "entry_index": None
            if f.get("entry_index") is None
            else _integer(f["entry_index"], 256),
        }
        for key, pattern in {"chunk": r"[A-Za-z0-9 ]{4}", "marker": r"FF[A-F0-9]{2}"}.items():
            if f.get(key) is not None:
                finding[key] = _pattern(f[key], pattern)
        if f.get("message") is not None:
            finding["message"] = _text(f["message"], 160)
        if f.get("byte_offset") is not None:
            finding["byte_offset"] = _integer(f["byte_offset"], MAX_INPUT_BYTES)
        findings.append(finding)
    report: SecurityReport = {
        "report_version": "1",
        "inspection_status": r["inspection_status"],
        "profile": _profile(r.get("profile")),
        "attempt_id": _text(r.get("attempt_id"), 32),
        "started_at": _integer(r.get("started_at")),
        "completed_at": _integer(r.get("completed_at")),
        "file": file,
        "scanner": scanner,
        "checks": _checks(r.get("checks")),
        "archive": archive,
        "sanitization": derivative,
        "findings": findings,
        "findings_truncated": _boolean(r.get("findings_truncated")),
    }
    return SecurityReportResult(job_id, "available", report)


FORMATS = set(
    [
        "jpeg",
        "png",
        "webp",
        "gif",
        "bmp",
        "tiff",
        "avif",
        "mp4",
        "mov",
        "webm",
        "matroska",
        "mp3",
        "wav",
        "flac",
        "ogg",
        "aac",
        "aiff",
        "caf",
        "zip",
        "pdf",
        "executable",
        "svg",
        "html",
        "manifest",
    ]
)
ALIASES = {"jpg": "jpeg", "wave": "wav", "m4a": "mp4", "mkv": "matroska"}
NEGATIVE_FINDINGS: set[str] = {
    "threat_detected",
    "unsafe_archive_path",
    "archive_symlink",
    "malformed_data",
    "wav_riff_size_mismatch",
    "wav_chunk_truncated",
    "wav_required_chunk_missing",
    "wav_format_invalid",
    "wav_adpcm_block_invalid",
    "id3_header_invalid",
    "id3_tag_truncated",
    "mp3_frame_header_invalid",
    "mp3_frame_truncated",
    "flac_streaminfo_invalid",
    "flac_metadata_truncated",
    "flac_streaminfo_missing",
    "ogg_page_crc_mismatch",
    "ogg_page_truncated",
    "ogg_page_sequence_invalid",
    "ogg_end_marker_missing",
    "aac_frame_length_invalid",
    "aac_frame_truncated",
    "aac_frame_header_invalid",
    "mp4_box_size_invalid",
    "mp4_box_truncated",
    "mp4_required_box_missing",
    "png_chunk_crc_mismatch",
    "jpeg_segment_length_invalid",
    "jpeg_segment_truncated",
    "jpeg_end_marker_missing",
    "jpeg_frame_header_missing",
    "png_chunk_truncated",
    "png_ihdr_length_invalid",
    "png_duplicate_chunk",
    "png_chunk_order_invalid",
    "png_required_chunk_missing",
    "webp_riff_size_mismatch",
    "webp_chunk_truncated",
    "webp_chunk_padding_invalid",
    "webp_extended_header_invalid",
    "webp_image_data_missing",
    "archive_crc_mismatch",
    "archive_decompression_failed",
    "archive_structure_invalid",
    "ambiguous_type",
}


def _format(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    result = ALIASES.get(value.lower(), value.lower())
    return result if result in FORMATS else None


def evaluate_file_report(
    result: SecurityReportResult | Mapping[str, Any],
    *,
    allowed_formats: Sequence[str],
    require_complete_inspection: bool = True,
    require_valid_structure: bool = True,
    require_malware_scan: bool = True,
    require_deep_validation: bool = False,
    archive_entry_formats: Sequence[str] | None = None,
    require_sanitized_derivative: bool = False,
    max_scan_age_seconds: int | None = None,
) -> FileReportDecision:
    """Apply application policy on your backend; never authorizes platform processing."""
    try:
        if isinstance(result, SecurityReportResult):
            result = {"job_id": result.job_id, "status": result.status, "report": result.report}
        elif "report_version" in result:
            result = {"job_id": "policy", "status": "available", "report": result}
        parsed = parse_security_report(result)
    except (ValidationError, TypeError):
        return FileReportDecision(False, ["invalid_security_report"])
    if parsed.report is None:
        return FileReportDecision(False, ["inspection_pending"])
    r = parsed.report
    reasons: list[str] = []

    def reject(reason: str) -> None:
        if reason not in reasons:
            reasons.append(reason)

    def complete(check: InspectionCheck, expected: str) -> bool:
        return (
            check["status"] == "completed"
            and check["complete"] is True
            and check["result"] == expected
        )

    flags = (
        require_complete_inspection,
        require_valid_structure,
        require_malware_scan,
        require_deep_validation,
        require_sanitized_derivative,
    )
    if any(type(flag) is not bool for flag in flags):
        reject("invalid_policy")
    allowed = (
        [_format(f) for f in allowed_formats] if isinstance(allowed_formats, (list, tuple)) else []
    )
    if not allowed or None in allowed:
        reject("invalid_format_policy")
    file, checks, scanner = r["file"] or {}, r["checks"], r["scanner"] or {}
    if not file.get("sha256"):
        reject("missing_identity")
    if (
        _format(file.get("detected_format")) not in allowed
        or _format(file.get("detected_format")) is None
    ):
        reject("format_not_allowed")
    if file.get("ambiguous") is not False or not complete(checks["identification"], "identified"):
        reject("ambiguous_or_missing_identification")
    if checks["malware"]["result"] == "detected":
        reject("threat_detected")
    if require_complete_inspection and (
        r["inspection_status"] != "complete"
        or any(
            c["requested"] and (c["status"] != "completed" or not c["complete"])
            for c in checks.values()
        )
    ):
        reject("inspection_incomplete")
    if require_malware_scan and (
        not complete(checks["malware"], "no_threat_detected")
        or checks["malware"]["coverage"] != "antivirus"
        or not scanner.get("database_sha256")
        or scanner.get("database_version", 0) < 1
    ):
        reject("malware_evidence_missing")
    if require_valid_structure and not complete(checks["structure"], "valid"):
        reject("structure_not_valid")
    expected_deep = "zip_entries" if file.get("detected_format") == "zip" else "full_decode"
    if require_deep_validation and (
        not complete(checks["deep_validation"], "valid")
        or checks["deep_validation"]["coverage"] != expected_deep
    ):
        reject("deep_validation_missing")
    now = time.time()
    if max_scan_age_seconds is not None and (
        type(max_scan_age_seconds) is not int
        or max_scan_age_seconds < 1
        or not 0 < r["completed_at"] <= now
        or now - r["completed_at"] > max_scan_age_seconds
    ):
        reject("scan_age_exceeded")
    derivative = r["sanitization"] or {}
    if require_sanitized_derivative and (
        not complete(checks["sanitization"], "reencoded")
        or derivative.get("reinspection_completed") is not True
        or derivative.get("source_sha256") != file.get("sha256")
        or not derivative.get("sha256")
    ):
        reject("sanitized_derivative_missing")
    if archive_entry_formats is not None:
        entry_formats = (
            [_format(f) for f in archive_entry_formats]
            if isinstance(archive_entry_formats, (list, tuple))
            else []
        )
        archive = r["archive"] or {}
        if not entry_formats or None in entry_formats:
            reject("invalid_entry_policy")
        if (
            file.get("detected_format") != "zip"
            or not complete(checks["archive"], "inspected")
            or archive.get("entries_complete") is not True
            or archive.get("entries_truncated") is not False
            or len(archive.get("entries", [])) != archive.get("entries_total")
        ):
            reject("archive_entry_coverage_incomplete")
        for entry in archive.get("entries", []):
            ec = cast(dict[str, InspectionCheck], entry["checks"])
            if (
                _format(entry["detected_format"]) not in entry_formats
                or _format(entry["detected_format"]) is None
            ):
                reject("archive_entry_format_not_allowed")
            deep = "zip_entries" if entry["detected_format"] == "zip" else "full_decode"
            if (
                entry["encrypted"]
                or not complete(ec["identification"], "identified")
                or not complete(ec["structure"], "valid")
                or not complete(ec["malware"], "no_threat_detected")
                or ec["malware"]["coverage"] != "antivirus"
                or (
                    require_deep_validation
                    and (
                        not complete(ec["deep_validation"], "valid")
                        or ec["deep_validation"]["coverage"] != deep
                    )
                )
            ):
                reject("archive_entry_evidence_missing")
    if r["findings_truncated"]:
        reject("findings_incomplete")
    for finding in r["findings"]:
        if finding["code"] in NEGATIVE_FINDINGS:
            reject(finding["code"])
    return FileReportDecision(not reasons, reasons)

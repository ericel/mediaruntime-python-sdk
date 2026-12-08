from __future__ import annotations

import math
import mimetypes
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ._utils import object_dict
from .errors import MediaRuntimeAPIError, MediaRuntimeTimeoutError, ValidationError
from .models import UploadFileResult, UploadTarget
from .transport import Transport

Source = str | Path


def _target(value: Any) -> UploadTarget:
    data = object_dict(value)
    raw_headers = object_dict(data.get("upload_headers"))
    if "scan_required" in data and type(data["scan_required"]) is not bool:
        raise MediaRuntimeAPIError("Invalid upload scanning policy", status=502)
    max_bytes = data.get("max_bytes")
    if data.get("scan_required") and (type(max_bytes) is not int or max_bytes <= 0):
        raise MediaRuntimeAPIError("Invalid scanned upload size limit", status=502)
    return UploadTarget(
        scan_required=data.get("scan_required", False),
        max_bytes=data.get("max_bytes") if data.get("scan_required") else None,
        upload_url=str(data.get("upload_url") or ""),
        file_uri=str(data.get("file_uri") or ""),
        upload_headers={
            str(key): item for key, item in raw_headers.items() if isinstance(item, str)
        },
    )


_POLICY_TTL_SECONDS = 300.0
_SCANNED = re.compile(r"^gs://[^/]+/scanned/")
_QUARANTINED = re.compile(r"^gs://[^/]+/incoming/")
# Owned inputs written by older upload flows; they must be copied into quarantine.
_LEGACY_UPLOAD = re.compile(r"^gs://[^/]+/(?:uploads|db-accounts/[^/]+/uploads)/")


class UploadsClient:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._policy: tuple[bool, float] | None = None

    def scan_required(self) -> bool:
        """Whether this account may submit only malware-scanned sources. Cached briefly."""
        now = time.monotonic()
        if self._policy is not None and self._policy[1] > now:
            return self._policy[0]
        try:
            value = self._transport.request("GET", "/uploads/policy", retry="safe")
        except MediaRuntimeAPIError as error:
            # Gateways released before upload scanning have no policy endpoint.
            if error.status != 404:
                raise
            required = False
        else:
            data = object_dict(value)
            if type(data.get("scan_required")) is not bool:
                raise MediaRuntimeAPIError("Invalid upload scanning policy", status=502)
            required = data["scan_required"]
        self._policy = (required, now + _POLICY_TTL_SECONDS)
        return required

    def import_source(self, source: str, *, timeout: float = 600, poll_interval: float = 5) -> str:
        """Copy an HTTP(S) or older owned input into private quarantine; return its cleared copy."""
        value = object_dict(
            self._transport.request(
                "POST", "/uploads/import", body={"source": source}, retry="never"
            )
        )
        file_uri = value.get("file_uri")
        if not isinstance(file_uri, str) or not _QUARANTINED.match(file_uri):
            raise MediaRuntimeAPIError("Source import did not return a private upload", status=502)
        return self.wait_for_scan(file_uri, timeout=timeout, poll_interval=poll_interval)

    def admit_source(self, source: str) -> str:
        """Return a source the API will accept: a scanned copy when the account requires it."""
        if _SCANNED.match(source) or not self.scan_required():
            return source
        if _QUARANTINED.match(source):
            return self.wait_for_scan(source)
        if source.lower().startswith(("http://", "https://")) or _LEGACY_UPLOAD.match(source):
            return self.import_source(source)
        # Remaining gs:// objects (for example first-party Sandbox examples) are decided by the API.
        return source

    def create_target(
        self,
        filename: str,
        content_type: str = "application/octet-stream",
        *,
        security_inspection: bool = False,
    ) -> UploadTarget:
        if type(security_inspection) is not bool:
            raise ValidationError(
                "security_inspection must be boolean", status=400, field="security_inspection"
            )
        if not filename.strip():
            raise ValidationError("filename must not be empty", status=400, field="filename")
        return _target(
            self._transport.request(
                "POST",
                "/upload-url",
                body={
                    "filename": filename,
                    "content_type": content_type,
                    **({"security_inspection": True} if security_inspection else {}),
                },
                retry="never",
            )
        )

    def upload_file(
        self,
        path: str | Path,
        *,
        content_type: str | None = None,
        security_inspection: bool = False,
    ) -> UploadFileResult:
        source = Path(path).expanduser().resolve()
        if not source.is_file():
            raise ValidationError(
                f"Source is not a regular file: {source}",
                status=400,
                field="source",
            )
        resolved_type = (
            content_type or mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        )
        # The API supplies the exact signed destination and any storage-provider headers.
        target = self.create_target(
            source.name, resolved_type, security_inspection=security_inspection
        )
        if target.max_bytes is not None and source.stat().st_size > target.max_bytes:
            raise ValidationError(
                "File exceeds the upload size limit", status=413, code="input_size_limit"
            )
        headers = dict(target.upload_headers)
        headers.setdefault("Content-Length", str(source.stat().st_size))
        with source.open("rb") as handle:
            self._transport.upload(target.upload_url, content=handle, headers=headers)
        file_uri = self.wait_for_scan(target.file_uri) if target.scan_required else target.file_uri
        # Never return a pending quarantine URI as a usable source.
        return UploadFileResult(
            upload_url=target.upload_url,
            file_uri=file_uri,
            scan_required=target.scan_required,
            max_bytes=target.max_bytes,
            upload_headers=target.upload_headers,
            filename=source.name,
            content_type=resolved_type,
        )

    def wait_for_scan(self, source: str, *, timeout: float = 600, poll_interval: float = 5) -> str:
        if (
            not source.startswith("gs://")
            or not math.isfinite(timeout)
            or timeout <= 0
            or not math.isfinite(poll_interval)
            or poll_interval < 0
        ):
            raise ValidationError("Invalid upload scan wait options", status=400)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                result = object_dict(
                    self._transport.request(
                        "GET", "/uploads/status", query={"source": source}, retry="safe"
                    )
                )
            except MediaRuntimeAPIError as error:
                if error.status != 429 and error.status < 500:
                    raise
                result = {"status": "pending"}
            if time.monotonic() >= deadline:
                break
            if (
                result.get("status") == "clean"
                and isinstance(result.get("file_uri"), str)
                and result["file_uri"].startswith("gs://")
            ):
                return str(result["file_uri"])
            if result.get("status") == "blocked":
                raise ValidationError(
                    "Upload was not cleared for processing",
                    status=422,
                    code="upload_blocked",
                    details={"reason": result.get("reason")},
                )
            if result.get("status") != "pending":
                raise MediaRuntimeAPIError("Invalid upload scan response", status=502)
            time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
        raise MediaRuntimeTimeoutError("Upload scanning timed out; the file remains private")

    def resolve_source(self, source: Source, *, security_inspection: bool = False) -> str:
        value = str(source).strip()
        if not value:
            raise ValidationError("source must not be empty", status=400, field="source")
        parsed = urlparse(value)
        # Local paths upload to private storage. Remote sources are imported and scanned when
        # required; paid inspection scans its own isolated copy instead.
        if parsed.scheme.lower() in {"http", "https", "gs"}:
            return value if security_inspection else self.admit_source(value)
        if parsed.scheme.lower() == "file":
            return self.upload_file(
                Path(parsed.path), security_inspection=security_inspection
            ).file_uri
        if parsed.scheme:
            raise ValidationError(
                f"Unsupported source protocol: {parsed.scheme}",
                status=400,
                field="source",
            )
        return self.upload_file(value, security_inspection=security_inspection).file_uri

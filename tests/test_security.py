from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import httpx
import pytest

from mediaruntime import MediaRuntime, MediaRuntimeAPIError, ValidationError, evaluate_file_report

CASES = json.loads((Path(__file__).parent / "fixtures/inspection-policy.json").read_text())
KEYS = {
    "allowedFormats": "allowed_formats",
    "requireDeepValidation": "require_deep_validation",
    "archiveEntryFormats": "archive_entry_formats",
    "requireSanitizedDerivative": "require_sanitized_derivative",
}


def client(handler):
    return MediaRuntime(
        api_key="fixture-key",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


@pytest.mark.parametrize("fixture", CASES, ids=lambda f: f["name"])
def test_shared_policy(fixture):
    api = client(lambda request: httpx.Response(200, json=fixture["response"]))
    if fixture["invalid"]:
        with pytest.raises(ValidationError, match="Invalid file inspection response"):
            api.jobs.get_security_report("job_fixture")
        assert not evaluate_file_report(fixture["response"], allowed_formats=["jpg"]).accepted
        return
    result = api.jobs.get_security_report("job_fixture")
    decision = evaluate_file_report(result, **{KEYS[k]: v for k, v in fixture["policy"].items()})
    assert decision.accepted == fixture["accepted"]
    if fixture["reason"]:
        assert fixture["reason"] in decision.reasons
    if result.report:
        assert result.report["archive"] == fixture["response"]["report"]["archive"]
        for actual, expected in zip(
            result.report["findings"], fixture["response"]["report"]["findings"], strict=True
        ):
            for key in ("code", "chunk", "marker", "message", "byte_offset"):
                assert actual.get(key) == expected.get(key)


def quote():
    return {
        "pricing_version": "inspection-v2",
        "profile": {
            "id": "file_inspection_v1",
            "version": "1",
            "tier": "premium",
            "deep_validation": True,
            "sanitization": "jpeg",
        },
        "currency": "USD",
        "unit_bytes": 67108864,
        "base_cents": 49,
        "unit_rate_cents": 1,
        "max_input_bytes": 200,
        "quoted_amount_cents": 50,
        "limits": {},
        "unsupported_sanitization_rate": {
            "unit_bytes": 67108864,
            "base_cents": 39,
            "unit_rate_cents": 1,
        },
    }


def test_quote_private_upload_submission_and_terminal_report(tmp_path):
    source = tmp_path / "image.jpg"
    source.write_bytes(b"fixture bytes")
    calls = []
    security = dict(
        enabled=True, tier="premium", deep_validation=True, sanitization="jpeg", max_input_bytes=200
    )

    def handle(request):
        calls.append(request)
        path = request.url.path
        if request.url.host == "storage.example.test":
            assert request.method == "PUT"
            assert "x-api-key" not in request.headers
            assert request.content == b"fixture bytes"
            return httpx.Response(200)
        assert request.headers["x-api-key"] == "fixture-key"
        if path.endswith("/security/estimate"):
            assert json.loads(request.content) == security
            return httpx.Response(200, json=quote())
        if path.endswith("/upload-url"):
            assert json.loads(request.content)["security_inspection"] is True
            return httpx.Response(
                200,
                json={
                    "upload_url": "https://storage.example.test/upload",
                    "file_uri": "gs://private/security-incoming/file",
                    "upload_headers": {"Content-Type": "image/jpeg"},
                },
            )
        if request.method == "POST" and path.endswith("/jobs"):
            body = json.loads(request.content)
            assert body["outputs"] == []
            assert body["source"] == "gs://private/security-incoming/file"
            assert body["security"] == {
                **security,
                "pricing_version": "inspection-v2",
                "max_charge_cents": 50,
            }
            assert "allowed_formats" not in body["security"]
            assert request.headers["idempotency-key"] == "business-upload-1"
            return httpx.Response(200, json={"job_id": "job_fixture", "status": "QUEUED"})
        if path.endswith("/security-report"):
            return httpx.Response(200, json=CASES[0]["response"])
        return httpx.Response(
            200,
            json={
                "job_id": "job_fixture",
                "status": "FAILED",
                "inspection_quote": quote(),
                "inspection_billing": {"charged_cents": 0},
                "security": {"report_expired": False},
            },
        )

    api = client(handle)
    q = api.jobs.estimate_security(security)
    assert q.unsupported_sanitization_rate["base_cents"] == 39
    job = api.jobs.create(
        source=source,
        outputs=[],
        security={
            **security,
            "pricing_version": q.pricing_version,
            "max_charge_cents": q.quoted_amount_cents,
        },
        idempotency_key="business-upload-1",
    )
    details = job.wait()
    assert details.status == "FAILED"
    assert details.inspection_billing == {"charged_cents": 0}
    assert details.inspection_quote["pricing_version"] == "inspection-v2"
    assert details.security["report_expired"] is False
    assert api.jobs.get_security_report(job.id).status == "available"
    assert len(calls) == 6


@pytest.mark.parametrize(
    "options",
    [
        {"enabled": "true"},
        {"enabled": True, "allowed_formats": ["png"]},
        {"enabled": True, "max_input_bytes": True},
        {"enabled": True, "max_input_bytes": 0},
        {"enabled": True, "max_input_bytes": 536870913},
        {"enabled": True, "pricing_version": "bad price"},
        {"enabled": True, "supplied_filename": "../image.jpg"},
        {"enabled": True, "declared_mime": "invalid"},
        {"enabled": True, "tier": "standard", "deep_validation": True},
        {"enabled": True, "tier": "premium", "sanitization": "jpeg"},
        {
            "enabled": True,
            "tier": "premium",
            "sanitization": "jpeg",
            "deep_validation": True,
            "mode": "enforce",
        },
    ],
)
def test_invalid_options_before_network(options):
    calls = []
    api = client(lambda request: calls.append(request))
    with pytest.raises(ValidationError):
        api.jobs.create(source="./must-not-upload.jpg", outputs=[], security=options)
    assert not calls


@pytest.mark.parametrize(
    "extras",
    [
        dict(recipe="web-video@1"),
        dict(moderation={"enabled": True}),
        dict(watermark={}),
        dict(outputs=["image.web"]),
        dict(inputs=[{"source": "./a.jpg"}]),
    ],
)
def test_invalid_combinations_before_upload(extras):
    calls = []
    api = client(lambda request: calls.append(request))
    with pytest.raises(ValidationError):
        api.jobs.create(
            **{
                "source": "./must-not-upload.jpg",
                "outputs": [],
                "security": {"enabled": True},
                **extras,
            }
        )
    assert not calls


def test_enforcement_uses_same_job_and_keeps_application_policy_local():
    def handle(request):
        body = json.loads(request.content)
        assert body["outputs"] == ["image.web"]
        assert body["security"]["mode"] == "enforce"
        return httpx.Response(200, json={"id": "job_enforced", "status": "QUEUED"})

    assert (
        client(handle)
        .jobs.create(
            source="https://example.test/a.png",
            outputs=["image.web"],
            security={"enabled": True, "mode": "enforce"},
        )
        .id
        == "job_enforced"
    )


def test_binary_bundle_and_cancellation():
    payload = b"PK\x03\x04\x00\xff\x80"

    def handle(request):
        assert request.headers["x-api-key"] == "fixture-key"
        assert "/job%2Fone/" in request.url.raw_path.decode()
        if request.url.path.endswith("/security-cancel"):
            assert request.method == "POST"
            return httpx.Response(204)
        assert request.headers["accept"] == "application/zip"
        return httpx.Response(200, content=payload, headers={"Content-Type": "application/zip"})

    api = client(handle)
    assert api.jobs.get_security_bundle("job/one") == payload
    assert api.jobs.cancel_security_inspection("job/one") is None


@pytest.mark.parametrize("status", [404, 409, 410, 503])
def test_binary_errors_are_not_downloaded(status):
    api = client(lambda request: httpx.Response(status, json={"detail": "Unavailable"}))
    with pytest.raises(MediaRuntimeAPIError) as error:
        api.jobs.get_security_bundle("job_fixture")
    assert error.value.status == status


@pytest.mark.parametrize(
    "url,expires",
    [
        ("http://storage.example.test/file", 300),
        ("https://user:secret@storage.example.test/file", 300),
        ("https://storage.example.test/file", 301),
        ("https://storage.example.test/file", True),
        ("https://storage.example.test:bad/file", 300),
    ],
)
def test_invalid_derivative_links(url, expires):
    api = client(
        lambda request: httpx.Response(
            200, json={"download_url": url, "expires_in_seconds": expires}
        )
    )
    with pytest.raises(ValidationError):
        api.jobs.get_security_derivative("job_fixture")


def test_derivative_link_and_quote_bounds():
    result = client(
        lambda request: httpx.Response(
            200,
            json={"download_url": "https://storage.example.test/file", "expires_in_seconds": 300},
        )
    ).jobs.get_security_derivative("job_fixture")
    assert result.expires_in_seconds == 300
    for value in (0, True, 50):
        q = deepcopy(quote())
        q["unsupported_sanitization_rate"]["base_cents"] = value
        with pytest.raises(ValidationError):
            client(lambda request, q=q: httpx.Response(200, json=q)).jobs.estimate_security(
                {"enabled": True}
            )

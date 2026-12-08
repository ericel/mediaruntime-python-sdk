import json as _json
from unittest.mock import Mock

import httpx
import pytest

from mediaruntime import MediaRuntime
from mediaruntime.errors import MediaRuntimeAPIError, MediaRuntimeTimeoutError
from mediaruntime.uploads import UploadsClient


def test_pending_waits_for_approved_uri():
    t = Mock()
    t.request.side_effect = [
        {"status": "pending"},
        {"status": "clean", "file_uri": "gs://approved/clean"},
    ]
    assert (
        UploadsClient(t).wait_for_scan("gs://private/input", poll_interval=0)
        == "gs://approved/clean"
    )
    assert t.request.call_count == 2


@pytest.mark.parametrize(
    "result",
    [
        {"status": "blocked", "reason": "threat_detected"},
        {"status": "clean"},
        {"status": "unknown"},
    ],
)
def test_invalid_results_fail_closed(result):
    t = Mock()
    t.request.return_value = result
    with pytest.raises(MediaRuntimeAPIError) as error:
        UploadsClient(t).wait_for_scan("gs://private/input")
    assert error.value.status == (422 if result["status"] == "blocked" else 502)


def test_timeout_leaves_source_private():
    t = Mock()
    t.request.return_value = {"status": "pending"}
    with pytest.raises(MediaRuntimeTimeoutError):
        UploadsClient(t).wait_for_scan("gs://private/input", timeout=0.01, poll_interval=0.02)


def test_upload_returns_approved_uri(tmp_path):
    file = tmp_path / "image.png"
    file.write_bytes(b"fixture")
    t = Mock()
    t.request.side_effect = [
        {
            "upload_url": "https://storage.test/upload",
            "file_uri": "gs://private/input",
            "scan_required": True,
            "max_bytes": 1024,
            "upload_headers": {"x-goog-if-generation-match": "0"},
        },
        {"status": "clean", "file_uri": "gs://approved/clean"},
    ]
    result = UploadsClient(t).upload_file(file)
    assert result.file_uri == "gs://approved/clean"
    assert t.upload.call_args.kwargs["headers"] == {
        "x-goog-if-generation-match": "0",
        "Content-Length": "7",
    }


def test_oversize_rejected_before_upload(tmp_path):
    file = tmp_path / "image.png"
    file.write_bytes(b"fixture")
    t = Mock()
    t.request.return_value = {
        "upload_url": "https://storage.test/upload",
        "file_uri": "gs://private/input",
        "scan_required": True,
        "max_bytes": 1,
    }
    with pytest.raises(MediaRuntimeAPIError) as error:
        UploadsClient(t).upload_file(file)
    assert error.value.status == 413
    t.upload.assert_not_called()


def _scanning_gateway(policy_status=200, scan_required=True):
    calls, jobs = [], []

    def handler(request):
        path = request.url.path.removeprefix("/v1")
        body = _json.loads(request.content) if request.content else None
        calls.append((request.method, path, body))
        if path == "/uploads/policy":
            return httpx.Response(
                policy_status,
                json={"scan_required": scan_required, "max_bytes": 1024}
                if policy_status == 200
                else {"detail": "Not Found"},
            )
        if path == "/uploads/import":
            return httpx.Response(
                200,
                json={
                    "file_uri": "gs://quarantine/incoming/acc_test/" + "a" * 32 + "/input",
                    "status": "pending",
                    "scan_required": True,
                },
            )
        if path == "/uploads/status":
            n = sum(1 for c in calls if c[1] == "/uploads/status")
            return httpx.Response(
                200,
                json={"status": "clean", "file_uri": f"gs://approved/scanned/acc_test/cleared_{n}"},
            )
        jobs.append(body)
        return httpx.Response(
            200, json={"job_id": "job_scanned", "status": "QUEUED", "tier": "standard"}
        )

    media = MediaRuntime(
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    return media, calls, jobs


@pytest.mark.real_upload_policy
def test_scan_required_accounts_submit_only_cleared_sources():
    media, calls, jobs = _scanning_gateway()
    media.jobs.create(
        inputs=[
            {"source": "https://cdn.example.test/a.mp4"},
            {"source": "gs://input/db-accounts/acc_test/uploads/b.mp4"},
            {"source": "gs://quarantine/incoming/acc_test/" + "b" * 32 + "/c.mp4"},
            {"source": "gs://approved/scanned/acc_test/already_1_d.mp4"},
        ],
        outputs=[{"type": "mp4", "preset": "mp4_720p_h264_aac"}],
    )
    assert [c[2]["source"] for c in calls if c[1] == "/uploads/import"] == [
        "https://cdn.example.test/a.mp4",
        "gs://input/db-accounts/acc_test/uploads/b.mp4",
    ]
    assert sum(1 for c in calls if c[1] == "/uploads/policy") == 1
    sources = [i["source"] for i in jobs[0]["inputs"]]
    assert all(s.startswith("gs://approved/scanned/") for s in sources[:3])
    assert sources[3] == "gs://approved/scanned/acc_test/already_1_d.mp4"


@pytest.mark.real_upload_policy
def test_audiogram_assets_are_cleared_like_the_source():
    media, _, jobs = _scanning_gateway()
    media.jobs.create(
        source="gs://approved/scanned/acc_test/x_1_a.mp3",
        outputs=[
            {
                "type": "mp4",
                "preset": "audiogram_v1",
                "audiogram": {
                    "artwork_source": "https://cdn.example.test/art.png",
                    "captions_source": "https://cdn.example.test/c.vtt",
                    "burn_captions": True,
                },
            }
        ],
    )
    audiogram = jobs[0]["outputs"][0]["audiogram"]
    assert audiogram["artwork_source"].startswith("gs://approved/scanned/")
    assert audiogram["captions_source"].startswith("gs://approved/scanned/")


@pytest.mark.real_upload_policy
@pytest.mark.parametrize("status, required", [(200, False), (404, True)])
def test_unscanned_accounts_and_older_gateways_keep_sources(status, required):
    media, calls, jobs = _scanning_gateway(policy_status=status, scan_required=required)
    media.jobs.create(source="https://cdn.example.test/a.mp4", outputs=["video.web"])
    assert jobs[0]["source"] == "https://cdn.example.test/a.mp4"
    assert not [c for c in calls if c[1] == "/uploads/import"]


def test_import_without_private_upload_fails_closed():
    t = Mock()
    t.request.side_effect = [
        {"scan_required": True, "max_bytes": 1},
        {"file_uri": "https://cdn.example.test/a.mp4"},
    ]
    with pytest.raises(MediaRuntimeAPIError) as error:
        UploadsClient(t).admit_source("https://cdn.example.test/a.mp4")
    assert error.value.status == 502

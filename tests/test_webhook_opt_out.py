import json

import httpx
import pytest

from mediaruntime import MediaRuntime, ValidationError


@pytest.mark.parametrize("policy", [None, True, False])
def test_delivery_policy_round_trip(policy):
    bodies = []

    def handle(request):
        if request.method == "POST":
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"job_id": "job_test", "status": "QUEUED"})
        return httpx.Response(
            200, json={"job_id": "job_test", "status": "COMPLETED", "deliver_webhook": policy}
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        media = MediaRuntime(api_key="test", http_client=http)
        media.jobs.create(
            source="https://example.test/video.mp4", outputs=["video.web"], deliver_webhook=policy
        )
        assert bodies[0].get("deliver_webhook") is policy
        assert ("deliver_webhook" in bodies[0]) == (policy is not None)
        assert media.jobs.get("job_test").deliver_webhook is policy


@pytest.mark.parametrize("invalid", ["false", 0, 1])
def test_invalid_policy_fails_before_upload(invalid):
    media = MediaRuntime(api_key="test")
    with pytest.raises(ValidationError, match="must be a boolean"):
        media.jobs.create(source="missing.mp4", outputs=["video.web"], deliver_webhook=invalid)

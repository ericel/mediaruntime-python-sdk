"""Contract tests that predate upload scanning model an account that does not require it."""

import httpx
import pytest


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "real_upload_policy: let the test's own transport answer /uploads/policy"
    )


@pytest.fixture(autouse=True)
def unscanned_account_policy(request, monkeypatch):
    if request.node.get_closest_marker("real_upload_policy"):
        return
    original = httpx.MockTransport.__init__

    def init(self, handler):
        def answer(http_request):
            if http_request.url.path.endswith("/uploads/policy"):
                return httpx.Response(
                    200,
                    json={
                        "scan_required": False,
                        "max_bytes": None,
                        "input_prefix": "db-accounts/acc_test/uploads/",
                    },
                )
            return handler(http_request)

        original(self, answer)

    monkeypatch.setattr(httpx.MockTransport, "__init__", init)

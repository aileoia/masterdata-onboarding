"""What the tests read out of a page."""

import re

import pytest
from fastapi.testclient import TestClient


def form_token(client: TestClient, path: str) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).text)
    assert found is not None
    return found[1]


def service_log(caplog: pytest.LogCaptureFixture) -> str:
    """The log without the lines of the test client, which name every address."""
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if not record.name.startswith("httpx2")
    )

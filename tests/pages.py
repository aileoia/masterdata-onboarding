"""What the tests read out of a page."""

import re

from fastapi.testclient import TestClient


def form_token(client: TestClient, path: str) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).text)
    assert found is not None
    return found[1]

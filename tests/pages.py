"""What the tests read out of a page."""

import re
from html import unescape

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


def review_values(page: str) -> dict[str, str]:
    """What the browser would submit with "Approve", the token included."""
    form = page.partition('/approve"')[2].partition("</form>")[0]
    submitted: dict[str, str] = {}
    for tag in re.findall(r"<input[^>]*>", form):
        attributes = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        if attributes["type"] != "checkbox" or " checked" in tag:
            submitted[attributes["name"]] = unescape(attributes["value"])
    selects = re.findall(r'<select[^>]* name="([^"]+)">(.*?)</select>', form, re.DOTALL)
    for name, options in selects:
        chosen = re.search(r'value="([^"]*)" selected', options)
        submitted[name] = "" if chosen is None else unescape(chosen[1])
    return submitted

import logging

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from onboarding.csrf import csrf_token
from onboarding.security_headers import MAXIMUM_BODY_BYTES


@pytest.fixture
def form_client(application: FastAPI, client: TestClient) -> TestClient:
    """The client of an application that has a form and a failing page."""

    @application.get("/form")
    def show_form(request: Request) -> str:
        return csrf_token(request)

    @application.post("/form")
    async def submit_form(request: Request) -> str:
        return str((await request.form())["name"])

    @application.get("/failing")
    def fail() -> None:
        raise RuntimeError("Anna Beispiel")

    return client


def test_health_says_only_that_it_answers(client: TestClient) -> None:
    answer = client.get("/health")

    assert answer.status_code == 200
    assert answer.json() == {"status": "ok"}


def test_there_is_no_interface_description(client: TestClient) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


@pytest.mark.parametrize(
    ("path", "status_code"),
    [
        ("/health", 200),
        ("/static/style.css", 200),
        ("/unknown", 404),
        ("/failing", 500),
    ],
)
def test_every_response_has_the_security_headers(
    form_client: TestClient, path: str, status_code: int
) -> None:
    answer = form_client.get(path)

    assert answer.status_code == status_code
    assert answer.headers["Content-Security-Policy"] == (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
    )
    assert answer.headers["X-Content-Type-Options"] == "nosniff"
    assert answer.headers["Referrer-Policy"] == "no-referrer"
    is_page = answer.headers["Content-Type"].startswith("text/html")
    assert (answer.headers.get("Cache-Control") == "no-store") == is_page


def test_a_failure_shows_and_logs_its_place_but_not_its_message(
    form_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    page = form_client.get("/failing").text

    assert "Ein Fehler ist aufgetreten" in page
    assert "event=failure error=RuntimeError at=" in caplog.text
    assert "test_app.py:" in caplog.text
    for text in (page, caplog.text):
        assert "Beispiel" not in text


def test_no_failure_reaches_the_web_server(application: FastAPI) -> None:
    """uvicorn would log it with its message."""

    @application.get("/failing")
    def fail() -> None:
        raise RuntimeError("Anna Beispiel")

    # This client raises whatever leaves the application.
    with TestClient(application, base_url="https://join.example.com") as strict:
        assert strict.get("/failing").status_code == 500


def test_a_form_with_the_token_of_the_session_is_accepted(
    form_client: TestClient,
) -> None:
    token: str = form_client.get("/form").json()

    answer = form_client.post("/form", data={"csrf_token": token, "name": "Anna"})

    assert answer.status_code == 200
    assert answer.json() == "Anna"


@pytest.mark.parametrize("token", [None, "", "wrong", "fälsch"])
def test_a_form_without_the_token_is_refused(
    form_client: TestClient, token: str | None
) -> None:
    form_client.get("/form")
    fields = {"name": "Anna"} | ({} if token is None else {"csrf_token": token})

    assert form_client.post("/form", data=fields).status_code == 403


def test_a_form_without_a_session_is_refused(form_client: TestClient) -> None:
    answer = form_client.post("/form", data={"csrf_token": "", "name": "Anna"})

    assert answer.status_code == 403


def test_the_session_cookie_is_protected(form_client: TestClient) -> None:
    cookie = form_client.get("/form").headers["Set-Cookie"].lower()

    assert cookie.startswith("onboarding_session=")
    for attribute in ("httponly", "secure", "samesite=lax", "max-age=28800"):
        assert attribute in cookie


def test_a_body_above_the_limit_is_refused(form_client: TestClient) -> None:
    token: str = form_client.get("/form").json()
    fields = {"csrf_token": token, "name": ""}
    empty_length = len(f"csrf_token={token}&name=")

    fields["name"] = "a" * (MAXIMUM_BODY_BYTES - empty_length)
    assert form_client.post("/form", data=fields).status_code == 200
    fields["name"] += "a"
    refused = form_client.post("/form", data=fields)
    assert refused.status_code == 413
    assert refused.headers["X-Content-Type-Options"] == "nosniff"

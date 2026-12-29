import logging
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from onboarding.identity import Identity
from tests.conftest import FakeIdentityProvider, StoppedClock
from tests.pages import form_token


@pytest.mark.parametrize("group", ["vorstand", "ag-technik"])
def test_staff_reach_the_overview(
    client: TestClient, identity_provider: FakeIdentityProvider, group: str
) -> None:
    identity_provider.identity = Identity("anna", "Anna", "", frozenset({group}))

    answer = client.get("/admin/callback")

    assert (answer.status_code, answer.headers["Location"]) == (303, "/admin/")
    assert client.get("/admin/").status_code == 200


@pytest.mark.parametrize("groups", [frozenset[str](), frozenset({"eltern", "admin"})])
def test_everybody_else_is_refused_and_not_kept_logged_in(
    client: TestClient,
    identity_provider: FakeIdentityProvider,
    groups: frozenset[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    identity_provider.identity = Identity("paul", "Paul", "", groups)

    answer = client.get("/admin/callback")

    assert answer.status_code == 403
    assert "nur für den Vorstand" in answer.text
    assert "only for the board" in answer.text
    assert "event=login_refused staff=paul" in caplog.text
    assert "eltern" not in caplog.text
    assert client.get("/admin/").headers["Location"] == "/admin/login"


def test_a_refused_login_ends_an_earlier_one(
    staff_client: TestClient, identity_provider: FakeIdentityProvider
) -> None:
    identity_provider.identity = Identity("paul", "Paul", "", frozenset())

    assert staff_client.get("/admin/callback").status_code == 403
    assert staff_client.get("/admin/").status_code == 303


def test_without_a_login_no_staff_page_answers(client: TestClient) -> None:
    for path in ("/admin", "/admin/", "/admin/invites/new"):
        answer = client.get(path)
        if answer.status_code == 307:
            # Only the slash at the end was missing.
            answer = client.get(answer.headers["Location"])
        assert (answer.status_code, answer.headers["Location"]) == (303, "/admin/login")
    for path in ("/admin/logout", "/admin/invites/new", "/admin/invites/1/revoke"):
        assert client.post(path).status_code == 401


def test_a_new_staff_route_is_protected_as_well(
    application: FastAPI, client: TestClient
) -> None:
    @application.get("/admin/forgotten")
    def forgotten() -> str:
        return "secret"

    assert client.get("/admin/forgotten").status_code == 303


def test_a_login_ends_after_eight_hours(
    staff_client: TestClient, clock: StoppedClock
) -> None:
    clock.now += timedelta(hours=7, minutes=59)
    assert staff_client.get("/admin/").status_code == 200
    clock.now += timedelta(minutes=1)
    assert staff_client.get("/admin/").status_code == 303


def test_a_failed_login_offers_another_one(
    client: TestClient, identity_provider: FakeIdentityProvider
) -> None:
    identity_provider.identity = None

    answer = client.get("/admin/callback")

    assert answer.status_code == 401
    assert 'href="/admin/login"' in answer.text


def test_logging_out_needs_the_token_and_ends_the_session(
    staff_client: TestClient,
) -> None:
    assert staff_client.post("/admin/logout").status_code == 403
    token = form_token(staff_client, "/admin/")

    answer = staff_client.post("/admin/logout", data={"csrf_token": token})

    assert answer.headers["Location"] == "https://auth.example.com/end-session/"
    assert staff_client.get("/admin/").status_code == 303


def test_a_login_makes_a_new_form_token(staff_client: TestClient) -> None:
    before = form_token(staff_client, "/admin/")
    staff_client.get("/admin/callback")

    assert form_token(staff_client, "/admin/") != before

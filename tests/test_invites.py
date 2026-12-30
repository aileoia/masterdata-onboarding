import hashlib
import logging
import re
from datetime import timedelta

import pytest
import segno
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from onboarding.invites import create_invite, find_open_invite, revoke_invite
from onboarding.models import Invite, InviteState
from tests.conftest import StoppedClock
from tests.pages import form_token

LINK: re.Pattern[str] = re.compile(r"https://join\.example\.com/i/([\w-]{43})")


def create(client: TestClient, label: str = "Beispiel", days: str = "14") -> str:
    """Create an invite in the browser; the page that shows it."""
    token = form_token(client, "/admin/invites/new")
    answer = client.post(
        "/admin/invites/new",
        data={"csrf_token": token, "label": label, "days": days},
    )
    assert answer.status_code == 200
    assert answer.headers["Cache-Control"] == "no-store"
    page: str = answer.text
    return page


def link_token(page: str) -> str:
    found = LINK.search(page)
    assert found is not None
    return found[1]


def test_an_invite_is_shown_once_with_its_qr_code(
    staff_client: TestClient, database: Session, clock: StoppedClock
) -> None:
    page = create(staff_client)

    token = link_token(page)
    code = segno.make_qr(f"https://join.example.com/i/{token}", error="m")
    assert code.svg_inline(border=2, omitsize=True) in page
    # Without it the styles for paper would crop the code instead of scaling it.
    assert "viewBox" in page
    invite = database.scalars(select(Invite)).one()
    assert invite.token_sha256 == hashlib.sha256(token.encode()).hexdigest()
    assert invite.created_by == "vera.vorstand"
    assert invite.expires_at == clock.now + timedelta(days=14)
    overview = staff_client.get("/admin/").text
    assert "Beispiel" in overview
    assert LINK.search(overview) is None
    assert LINK.search(staff_client.get("/admin/invites/new").text) is None


def test_the_token_is_not_in_the_stored_invite(
    staff_client: TestClient, database: Session
) -> None:
    token = link_token(create(staff_client))

    values = database.connection().exec_driver_sql("SELECT * FROM invites").one()
    assert token not in " ".join(str(value) for value in values)


def test_the_page_prints_only_what_the_family_needs(staff_client: TestClient) -> None:
    page = create(staff_client)
    styles = staff_client.get("/static/style.css").text

    print_styles = styles.partition("@media print")[2]
    assert re.search(r"\.page-header,\s*\.no-print\s*\{\s*display: none;", print_styles)
    main = page.partition("<main>")[2].partition("</main>")[0]
    # Everything in the main part is either the handout or not printed.
    parts = re.findall(r"^<(?:div|script)[^>]*>", main, flags=re.MULTILINE)
    assert parts == [
        '<div class="no-print">',
        '<div class="handout">',
        '<div class="no-print field">',
        '<script src="/static/copy.js" defer>',
    ]
    handout = main.partition('<div class="handout">')[2].partition(
        '<div class="no-print field">'
    )[0]
    for expected in (
        "Scannen Sie den Code",
        "Scan the code",
        "Gültig bis 22.01.2027, 13:00",
        "Valid until Jan 22, 2027, 13:00",
        "<svg",
    ):
        assert expected in handout
    assert LINK.search(handout)
    assert "Beispiel" not in handout


@pytest.mark.parametrize("days", ["0", "61", "-1", "", "zwei", "1.5", "9" * 5000])
def test_a_period_outside_the_limits_is_refused(
    staff_client: TestClient, database: Session, days: str
) -> None:
    token = form_token(staff_client, "/admin/invites/new")

    answer = staff_client.post(
        "/admin/invites/new",
        data={"csrf_token": token, "label": "Beispiel", "days": days},
    )

    assert answer.status_code == 400
    assert "von 1 bis 60" in answer.text
    assert 'value="Beispiel"' in answer.text
    assert database.scalars(select(Invite)).all() == []


def test_the_limits_themselves_and_an_empty_label_are_accepted(
    staff_client: TestClient,
) -> None:
    create(staff_client, days="1")
    create(staff_client, label="", days="60")

    assert "Ohne Bezeichnung" in staff_client.get("/admin/").text


def test_a_label_that_is_too_long_is_refused(staff_client: TestClient) -> None:
    create(staff_client, label="a" * 100)
    token = form_token(staff_client, "/admin/invites/new")

    answer = staff_client.post(
        "/admin/invites/new",
        data={"csrf_token": token, "label": "a" * 101, "days": "14"},
    )

    assert answer.status_code == 400


def test_a_label_is_escaped(staff_client: TestClient) -> None:
    create(staff_client, label="<script>alert(1)</script>")

    assert "<script>alert" not in staff_client.get("/admin/").text


def test_only_an_open_invite_is_found(database: Session, clock: StoppedClock) -> None:
    created = create_invite(database, "", 14, "vera.vorstand", clock.now)

    found = find_open_invite(database, created.token, clock.now)
    assert found is not None and found.id == created.invite.id
    assert find_open_invite(database, "unknown", clock.now) is None
    end = created.invite.expires_at
    assert find_open_invite(database, created.token, end) is None
    just_before = end - timedelta(microseconds=1)
    assert find_open_invite(database, created.token, just_before) is not None
    created.invite.state = InviteState.USED
    database.commit()
    assert find_open_invite(database, created.token, clock.now) is None


def test_revoking_needs_the_token_of_the_session(
    staff_client: TestClient, database: Session, clock: StoppedClock
) -> None:
    token = link_token(create(staff_client))
    invite = database.scalars(select(Invite)).one()
    path = f"/admin/invites/{invite.id}/revoke"

    assert staff_client.post(path).status_code == 403
    database.refresh(invite)
    assert invite.revoked_at is None

    clock.now += timedelta(hours=1)
    form = {"csrf_token": form_token(staff_client, "/admin/")}
    assert staff_client.post(path, data=form).status_code == 303

    database.refresh(invite)
    assert invite.state == InviteState.REVOKED
    assert invite.revoked_by == "vera.vorstand"
    assert invite.revoked_at == clock.now
    assert find_open_invite(database, token, clock.now) is None
    assert "Widerrufen von vera.vorstand" in staff_client.get("/admin/").text


def test_an_invite_is_revoked_only_while_it_is_open(
    database: Session, clock: StoppedClock
) -> None:
    invite = create_invite(database, "", 1, "vera.vorstand", clock.now).invite

    late = clock.now + timedelta(days=1)
    assert not revoke_invite(database, invite.id, "anna", late)
    assert revoke_invite(database, invite.id, "anna", clock.now)
    assert not revoke_invite(database, invite.id, "paul", clock.now)
    database.refresh(invite)
    assert invite.revoked_by == "anna"


def test_revoking_an_unknown_invite_is_not_found(staff_client: TestClient) -> None:
    form = {"csrf_token": form_token(staff_client, "/admin/")}

    answer = staff_client.post("/admin/invites/unknown/revoke", data=form)

    assert answer.status_code == 404


def test_closed_invites_are_listed_for_thirty_days(
    staff_client: TestClient, clock: StoppedClock
) -> None:
    create(staff_client, days="1")

    clock.now += timedelta(days=1)
    staff_client.get("/admin/callback")
    page = staff_client.get("/admin/").text
    assert "Abgelaufen am" in page
    assert "Es gibt keine offene Einladung" in page
    clock.now += timedelta(days=30, seconds=1)
    staff_client.get("/admin/callback")
    assert "Beispiel" not in staff_client.get("/admin/").text


def test_the_log_names_the_invite_and_the_staff_member_only(
    staff_client: TestClient, database: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    token = link_token(create(staff_client))
    invite = database.scalars(select(Invite)).one()
    form = {"csrf_token": form_token(staff_client, "/admin/")}
    staff_client.post(f"/admin/invites/{invite.id}/revoke", data=form)

    for event in ("invite_created", "invite_revoked"):
        assert f"event={event} invite={invite.id} staff=vera.vorstand" in caplog.text
    for secret in (token, "/i/", "Beispiel"):
        assert secret not in caplog.text

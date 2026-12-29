import logging
import re
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from html import unescape

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from masterdata.memory import MemoryMasterData
from onboarding.app import create_app
from onboarding.applications import store_application
from onboarding.database import database_url, open_engine
from onboarding.forms import ApplicationForm, check_form
from onboarding.i18n import Language
from onboarding.invites import create_invite, revoke_invite
from onboarding.models import Application, ApplicationState, Invite, InviteState
from onboarding.settings import Settings
from tests.conftest import FakeIdentityProvider, MemoryMailer, StoppedClock
from tests.families import FAMILY, SECOND_GUARDIAN, children, typed
from tests.pages import form_token, service_log

LABEL: str = "Einladung Beispiel"


@pytest.fixture
def token(database: Session, clock: StoppedClock) -> str:
    """The token of an open invite."""
    return create_invite(database, LABEL, 14, "vera.vorstand", clock.now).token


@pytest.fixture
def submit(
    client: TestClient, token: str
) -> Callable[[dict[str, str]], tuple[int, str]]:
    """Submit the family's form with changes; the status and the page."""

    def submit_changed(changes: dict[str, str]) -> tuple[int, str]:
        path = f"/i/{token}"
        form = {"csrf_token": form_token(client, path), "action": "submit"}
        answer = client.post(path, data=FAMILY | form | changes)
        return answer.status_code, answer.text

    return submit_changed


type Submit = Callable[[dict[str, str]], tuple[int, str]]


def values(page: str) -> dict[str, str]:
    """What the inputs of a page hold, without the token and the choices."""
    found: dict[str, str] = {}
    for tag in re.findall(r"<input[^>]*>", page):
        attributes = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        kind = attributes.get("type")
        if kind in ("radio", "checkbox") and " checked" not in tag:
            continue
        found[attributes["name"]] = unescape(attributes["value"])
    del found["csrf_token"]
    note = re.search(r"<textarea[^>]*>\n(.*?)</textarea>", page, flags=re.DOTALL)
    assert note is not None
    return found | {"note": unescape(note[1])}


def test_the_form_is_german_and_can_be_english(client: TestClient, token: str) -> None:
    german = client.get(f"/i/{token}", headers={"Accept-Language": "fr"})
    english = client.get(f"/i/{token}?lang=en")

    assert german.status_code == english.status_code == 200
    assert "<h1>Aufnahmeantrag</h1>" in german.text
    assert "<title>Aufnahmeantrag – Cocolores</title>" in german.text
    assert "<h1>Membership application</h1>" in english.text
    assert 'href="https://example.com/privacy"' in german.text


def test_every_closed_link_shows_the_same_page(
    client: TestClient, database: Session, clock: StoppedClock
) -> None:
    def new_invite(days: int) -> tuple[str, str]:
        created = create_invite(database, LABEL, days, "vera.vorstand", clock.now)
        return created.invite.id, created.token

    _, expired = new_invite(1)
    clock.now += timedelta(days=1)
    revoked_id, revoked = new_invite(14)
    revoke_invite(database, revoked_id, "vera.vorstand", clock.now)
    used_id, used = new_invite(14)
    database.get_one(Invite, used_id).state = InviteState.USED
    database.commit()

    pages = [client.get(f"/i/{each}") for each in ("unknown", expired, revoked, used)]

    assert {page.status_code for page in pages} == {404}
    assert len({page.text for page in pages}) == 1
    assert "Dieser Link gilt nicht mehr" in pages[0].text
    assert LABEL not in pages[0].text


def test_every_input_has_a_label_and_its_errors(submit: Submit) -> None:
    status_code, page = submit(
        SECOND_GUARDIAN
        | {
            "household.city": "",
            "guardians.0.membership": "",
            "guardians.1.email": "x",
            "privacy_consent": "",
            "note": "a" * 1001,
        }
    )

    assert status_code == 400
    identifiers = re.findall(r'\sid="([^"]+)"', page)
    assert len(identifiers) == len(set(identifiers))
    labels = set(re.findall(r'<label for="([^"]+)"', page))
    for tag in re.findall(r"<(?:input|textarea)[^>]*>", page):
        if 'type="hidden"' in tag or 'type="radio"' in tag or 'type="checkbox"' in tag:
            continue
        found = re.search(r'\sid="([^"]+)"', tag)
        assert found is not None and found[1] in labels
    for path in (
        "household.city",
        "guardians.0.membership",
        "guardians.1.email",
        "privacy_consent",
        "note",
    ):
        assert f'id="{path}-error"' in page
        assert re.search(rf'aria-describedby="[^"]*{re.escape(path)}-error', page)


def test_a_refused_form_keeps_every_value_and_stores_nothing(
    submit: Submit, database: Session, mailer: MemoryMailer
) -> None:
    changes = SECOND_GUARDIAN | {
        "household.postal_code": "1",
        "guardians.0.last_name": '"><script>',
        "note": "\nerste Zeile\n<b>zweite</b>",
    }

    status_code, page = submit(changes)

    assert status_code == 400
    assert "Bitte fünf Ziffern eingeben" in page
    kept = values(page)
    for path, value in (FAMILY | changes).items():
        assert kept[path] == value.strip()
    assert "<script>" not in page
    assert database.scalars(select(Application)).all() == []
    assert database.scalars(select(Invite)).one().state is InviteState.OPEN
    assert mailer.sent == []


def test_children_are_added_and_removed_without_losing_a_value(
    submit: Submit, database: Session
) -> None:
    status_code, page = submit(SECOND_GUARDIAN | {"action": "add_child"})

    assert status_code == 200
    kept = values(page)
    assert kept["child_count"] == "2"
    assert kept["children.1.first_name"] == ""
    for path, value in (FAMILY | SECOND_GUARDIAN | {"child_count": "2"}).items():
        assert kept[path] == value

    _, page = submit(children(3) | {"action": "remove_child:1"})
    kept = values(page)
    assert kept["child_count"] == "2"
    assert kept["children.0.first_name"] == "Kind0"
    assert kept["children.1.first_name"] == "Kind2"
    assert "children.2.first_name" not in kept
    assert kept["guardians.0.email"] == FAMILY["guardians.0.email"]
    assert database.scalars(select(Application)).all() == []


def test_there_are_between_one_and_six_children(submit: Submit) -> None:
    _, one = submit({"action": "remove_child:0"})
    assert values(one)["child_count"] == "1"
    assert 'value="remove_child' not in one

    _, six = submit(children(6) | {"action": "add_child"})
    assert values(six)["child_count"] == "6"
    assert 'value="add_child"' not in six


def test_changing_the_language_keeps_every_value(
    client: TestClient, token: str
) -> None:
    path = f"/i/{token}"
    form = {"csrf_token": form_token(client, path), "action": "show"}

    page = client.post(f"{path}?lang=en", data=FAMILY | form).text

    assert "<h1>Membership application</h1>" in page
    kept = values(page)
    for name, value in FAMILY.items():
        assert kept[name] == value


def test_the_enter_key_submits(client: TestClient, token: str) -> None:
    page = client.get(f"/i/{token}").text

    inside = page.partition('<form id="application"')[2]
    first_button = re.search(r"<button[^>]*>", inside)
    assert first_button is not None
    assert 'value="submit"' in first_button[0]


def test_a_valid_form_is_stored_once_and_uses_up_the_invite(
    submit: Submit,
    client: TestClient,
    token: str,
    database: Session,
    mailer: MemoryMailer,
    clock: StoppedClock,
) -> None:
    before = form_token(client, f"/i/{token}")
    status_code, page = submit({})

    assert status_code == 200
    assert "Vielen Dank!" in page
    application = database.scalars(select(Application)).one()
    assert re.fullmatch("[0-9a-f]{12}", application.id)
    assert application.state is ApplicationState.SUBMITTED
    assert application.language is Language.GERMAN
    assert application.submitted_at == clock.now
    assert application.payload is not None
    stored = ApplicationForm.model_validate_json(application.payload)
    assert stored == check_form(typed({}), clock.now.date())
    invite = database.scalars(select(Invite)).one()
    assert (invite.id, invite.state) == (application.invite_id, InviteState.USED)
    assert invite.used_at == clock.now

    again = client.post(
        f"/i/{token}", data=FAMILY | {"csrf_token": before, "action": "submit"}
    )
    assert again.status_code == 404
    assert "Dieser Link gilt nicht mehr" in again.text
    assert len(database.scalars(select(Application)).all()) == 1
    assert len(mailer.sent) == 1


def test_the_language_of_the_form_is_stored(
    client: TestClient, token: str, database: Session
) -> None:
    path = f"/i/{token}?lang=en"
    form = {"csrf_token": form_token(client, path), "action": "submit"}

    assert "Thank you!" in client.post(path, data=FAMILY | form).text
    assert database.scalars(select(Application)).one().language is Language.ENGLISH


def test_two_submissions_at_the_same_moment_store_one_application(
    token: str, database: Session, settings: Settings, clock: StoppedClock
) -> None:
    form = check_form(typed({}), clock.now.date())
    assert isinstance(form, ApplicationForm)
    engine = open_engine(database_url(settings.database_path))
    together = threading.Barrier(8)
    outcomes: list[bool] = []

    def submit_once() -> None:
        with Session(engine) as session:
            together.wait()
            stored = store_application(session, token, form, Language.GERMAN, clock.now)
            outcomes.append(stored is not None)

    threads = [threading.Thread(target=submit_once) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    engine.dispose()

    assert sorted(outcomes) == [False] * 7 + [True]
    assert len(database.scalars(select(Application)).all()) == 1


def test_a_failure_while_storing_leaves_the_invite_open(
    submit: Submit, database: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_session: Session) -> str:
        raise RuntimeError("Anna Beispiel")

    monkeypatch.setattr("onboarding.applications.new_application_id", fail)

    status_code, _ = submit({})

    assert status_code == 500
    assert database.scalars(select(Invite)).one().state is InviteState.OPEN
    assert database.scalars(select(Application)).all() == []


def test_a_form_without_the_token_of_the_session_is_refused(
    client: TestClient, token: str, database: Session
) -> None:
    answer = client.post(f"/i/{token}", data=FAMILY | {"action": "submit"})

    assert answer.status_code == 403
    assert database.scalars(select(Application)).all() == []


def test_the_notification_names_nobody(
    submit: Submit, database: Session, mailer: MemoryMailer
) -> None:
    submit(SECOND_GUARDIAN)

    (mail,) = mailer.sent
    application = database.scalars(select(Application)).one()
    assert mail["To"] == "staff@example.com"
    assert mail["From"] == "onboarding@example.com"
    assert mail["Subject"] == (
        "Cocolores: Neuer Aufnahmeantrag / New membership application"
    )
    body = mail.get_content()
    link = f"https://join.example.com/admin/applications/{application.id}"
    assert body == (
        "Ein neuer Aufnahmeantrag wartet auf die Prüfung.\n"
        f"Einladung: {LABEL}\n\n"
        "A new membership application is waiting for review.\n"
        f"Invite: {LABEL}\n\n"
        f"{link}\n"
    )


def test_a_broken_mail_server_does_not_lose_the_application(
    submit: Submit,
    database: Session,
    mailer: MemoryMailer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mailer.broken = True

    status_code, page = submit({})

    assert status_code == 200
    assert "Vielen Dank!" in page
    application = database.scalars(select(Application)).one()
    assert (
        f"event=mail_failed mail=notification application={application.id}"
        " error=SMTPRecipientsRefused"
    ) in caplog.text
    assert "staff@example.com" not in caplog.text


def test_without_an_address_nobody_is_notified(
    settings: Settings,
    identity_provider: FakeIdentityProvider,
    mailer: MemoryMailer,
    clock: StoppedClock,
    token: str,
    database: Session,
) -> None:
    quiet = create_app(
        replace(settings, notify_email=None),
        identity_provider,
        mailer,
        MemoryMasterData,
        clock,
    )
    path = f"/i/{token}"
    with TestClient(quiet, base_url="https://join.example.com") as client:
        form = {"csrf_token": form_token(client, path), "action": "submit"}
        assert client.post(path, data=FAMILY | form).status_code == 200

    assert len(database.scalars(select(Application)).all()) == 1
    assert mailer.sent == []


def test_the_log_holds_no_value_of_the_form(
    submit: Submit,
    token: str,
    database: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    submit({"guardians.0.iban": "DE00 1234"})
    submit(SECOND_GUARDIAN)

    application = database.scalars(select(Application)).one()
    assert (
        f"event=application_submitted application={application.id}"
        f" invite={application.invite_id}"
    ) in service_log(caplog)
    secrets = {
        value
        for path, value in (FAMILY | SECOND_GUARDIAN).items()
        if path.partition(".")[0] in ("household", "guardians", "children", "note")
        and value not in ("none", "paying_voting")
    }
    for secret in {*secrets, "DE89370400440532013000", "DE00", token, LABEL}:
        assert secret not in service_log(caplog)

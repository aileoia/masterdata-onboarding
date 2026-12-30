"""Reviewing, approving and rejecting applications."""

import json
import logging
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, timedelta
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from masterdata.interface import MasterDataError
from masterdata.model import (
    Child,
    Guardianship,
    Household,
    KitaGroup,
    Membership,
    MembershipStatus,
    Person,
    PostingPolicy,
    VotingEligibility,
)
from onboarding.applications import store_application
from onboarding.approval import Approvals
from onboarding.database import database_url, open_engine, session_factory
from onboarding.forms import ApplicationForm, check_form
from onboarding.housekeeping import housekeeping
from onboarding.i18n import Language
from onboarding.invites import create_invite, revoke_invite
from onboarding.mail import WelcomeMails
from onboarding.models import Application, ApplicationState, Invite, InviteState
from onboarding.review import suggested_review
from onboarding.settings import Settings
from tests.conftest import MemoryMailer, StoppedClock, WatchedMasterData
from tests.families import FAMILY, SECOND_GUARDIAN, typed
from tests.pages import form_token, review_values, service_log

LABEL: str = "Familie Beispiel"
STAFF: str = "vera.vorstand"
LIST_PATH: str = "/admin/applications"

type Submit = Callable[[dict[str, str]], str]


@pytest.fixture
def store(database: Session, clock: StoppedClock) -> Submit:
    """Store an application with changes to the family's form; its id."""

    def store_changed(changes: dict[str, str]) -> str:
        form = check_form(typed(changes), clock.now.date())
        assert isinstance(form, ApplicationForm)
        token = create_invite(database, LABEL, 14, STAFF, clock.now).token
        stored = store_application(database, token, form, Language.ENGLISH, clock.now)
        assert stored is not None
        application = database.scalars(
            select(Application).order_by(Application.submitted_at.desc())
        ).first()
        assert application is not None
        identifier = application.id
        database.commit()
        return identifier

    return store_changed


@pytest.fixture
def family(store: Submit) -> str:
    """The id of an application with two guardians and a child."""
    return store(SECOND_GUARDIAN)


@pytest.fixture
def approve(staff_client: TestClient) -> Callable[[str, dict[str, str]], int]:
    """Submit the review as the page shows it, with changes; the status."""

    def approve_changed(application_id: str, changes: dict[str, str]) -> int:
        path = f"{LIST_PATH}/{application_id}"
        review = review_values(staff_client.get(path).text)
        return staff_client.post(f"{path}/approve", data=review | changes).status_code

    return approve_changed


type Approve = Callable[[str, dict[str, str]], int]


@pytest.fixture
def engine(settings: Settings, client: TestClient) -> Iterator[Engine]:
    """A second connection to the running service's database."""
    opened = open_engine(database_url(settings.database_path))
    yield opened
    opened.dispose()


@pytest.fixture
def approvals(
    engine: Engine,
    settings: Settings,
    master_data: WatchedMasterData,
    mailer: MemoryMailer,
    clock: StoppedClock,
) -> Approvals:
    return Approvals(
        engine,
        session_factory(engine),
        lambda: master_data,
        mailer,
        WelcomeMails(
            settings.mail_from, None, settings.association_name, settings.recovery_url
        ),
        clock,
    )


def read(database: Session, application_id: str) -> Application:
    """The application as it is stored now, without holding the database."""
    database.expire_all()
    application = database.get_one(Application, application_id)
    database.expunge(application)
    database.commit()
    return application


def person(key: str, username: str | None, email: str | None) -> Person:
    return Person(
        key=key,
        first_name="Olga",
        last_name="Alt",
        birth_date=date(1980, 1, 1),
        household=None,
        email=email,
        phone=None,
        username=username,
        has_login_account=False,
        active=False,
        voting_eligibility=VotingEligibility.PARENT,
        staff_role=None,
        kita_group=None,
        iban=None,
    )


SUNS: KitaGroup = KitaGroup("sonnen", "Sonnen", PostingPolicy.PUBLIC, False)


def test_the_list_shows_what_waits_first(
    staff_client: TestClient,
    store: Submit,
    approve: Approve,
    master_data: WatchedMasterData,
    clock: StoppedClock,
) -> None:
    first = store({})
    clock.now += timedelta(hours=1)
    second = store({"guardians.0.first_name": "Zoe", "guardians.0.email": "z@x.de"})
    clock.now += timedelta(hours=1)
    decided = store({"guardians.0.first_name": "Ole", "guardians.0.email": "o@x.de"})
    assert approve(decided, {}) == 303
    master_data.creates_before_failure = 0
    assert approve(second, {}) == 303

    page = staff_client.get(LIST_PATH).text
    overview = staff_client.get("/admin/").text

    waiting, _, finished = page.partition("Entschieden")
    assert waiting.index(first) < waiting.index(second)
    assert "Freigabe nicht abgeschlossen" in waiting
    assert decided in finished and STAFF in finished
    assert "Ole" not in page
    assert "Anträge, die auf eine Entscheidung warten: 2" in overview

    clock.now += timedelta(days=31)
    staff_client.get("/admin/callback")
    assert decided not in staff_client.get(LIST_PATH).text


def test_the_page_shows_the_form_and_the_suggestions(
    staff_client: TestClient, family: str, master_data: WatchedMasterData
) -> None:
    master_data.create(SUNS)
    master_data.create(person("old", "anna.beispiel", None))

    page = staff_client.get(f"{LIST_PATH}/{family}").text
    review = review_values(page)
    del review["csrf_token"]

    for value in ("Musterweg 1", "01099", "Anna Beispiel", "paul.muster@example.com"):
        assert value in page
    assert "DE89370400440532013000" in page and "Mia hat eine Nussallergie." in page
    assert '<option value="sonnen">Sonnen</option>' in page
    assert review == {
        "household_name": "Beispiel / Muster",
        "guardians.0.gets_login": "yes",
        "guardians.0.username": "anna.beispiel2",
        "guardians.0.membership_since": "2027-01-08",
        "guardians.1.gets_login": "yes",
        "guardians.1.username": "paul.muster",
        "guardians.1.membership_since": "2027-01-08",
        "children.0.kita_group": "",
        "children.0.school_entry_year": "2031",
        "children.0.entry_date": "2027-03-01",
    }


def test_a_suggestion_that_breaks_a_rule_is_marked(
    staff_client: TestClient, store: Submit
) -> None:
    long_names = {
        "guardians.0.last_name": "a" * 100,
        "guardians.1.last_name": "b" * 100,
    }
    family = store(SECOND_GUARDIAN | long_names)

    page = staff_client.get(f"{LIST_PATH}/{family}").text

    assert 'id="household_name-error"' in page


def test_what_the_family_typed_is_escaped(
    staff_client: TestClient, store: Submit
) -> None:
    application_id = store({"note": "<script>alert(1)</script>"})

    page = staff_client.get(f"{LIST_PATH}/{application_id}").text

    assert "<script>alert" not in page
    assert "&lt;script&gt;alert(1)" in page


def test_an_approval_creates_exactly_the_family(
    family: str,
    approve: Approve,
    master_data: WatchedMasterData,
    database: Session,
    staff_client: TestClient,
) -> None:
    master_data.create(SUNS)

    status_code = approve(
        family,
        {
            "children.0.kita_group": "sonnen",
            "guardians.1.username": "",
            "guardians.1.gets_login": "",
            "guardians.1.membership_since": "2027-02-01",
        },
    )

    assert status_code == 303
    household = f"onboarding-{family}-household"
    anna, paul = (f"onboarding-{family}-guardian-{number}" for number in (1, 2))
    mia = f"onboarding-{family}-child-1"
    assert master_data.read(Household) == [
        Household(household, "Beispiel / Muster", "Musterweg 1", "01099", "Dresden")
    ]
    first = Person(
        key=anna,
        first_name="Anna",
        last_name="Beispiel",
        birth_date=date(1990, 2, 3),
        household=household,
        email="anna.beispiel@example.com",
        phone="+49 (351) 123/45-6",
        username="anna.beispiel",
        has_login_account=True,
        active=True,
        voting_eligibility=VotingEligibility.PARENT,
        staff_role=None,
        kita_group=None,
        iban="DE89370400440532013000",
    )
    second = replace(
        first,
        key=paul,
        first_name="Paul",
        last_name="Muster",
        birth_date=date(1988, 11, 12),
        email="paul.muster@example.com",
        phone=None,
        username=None,
        has_login_account=False,
        iban=None,
    )
    assert master_data.read(Person) == [first, second]
    assert master_data.read(Membership) == [
        Membership(anna, MembershipStatus("paying_voting"), date(2027, 1, 8)),
        Membership(paul, MembershipStatus("none"), date(2027, 2, 1)),
    ]
    assert master_data.read(Child) == [
        Child(
            mia,
            "Mia",
            "Beispiel",
            date(2025, 6, 7),
            household,
            "sonnen",
            2031,
            date(2027, 3, 1),
            True,
        )
    ]
    assert master_data.read(Guardianship) == [
        Guardianship(anna, mia),
        Guardianship(paul, mia),
    ]
    application = read(database, family)
    assert application.state is ApplicationState.APPROVED
    assert application.decided_by == STAFF
    assert application.created_keys is not None
    assert len(json.loads(application.created_keys)) == 8
    page = staff_client.get(f"{LIST_PATH}/{family}").text
    assert mia in page and "Beispiel" not in page


def test_a_child_without_a_kita_group_is_active(
    family: str, approve: Approve, master_data: WatchedMasterData
) -> None:
    assert approve(family, {"children.0.school_entry_year": ""}) == 303

    child = master_data.read(Child)[0]
    assert (child.kita_group, child.school_entry_year) == (None, None)
    assert child.active


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"guardians.0.username": "olga.alt"}, "Der Benutzername ist vergeben"),
        ({"guardians.0.username": "paul.muster"}, "denselben Benutzernamen"),
        ({"guardians.0.username": "akadmin"}, "Der Benutzername ist reserviert"),
        ({"guardians.0.username": "authentik1"}, "Der Benutzername ist reserviert"),
        ({"guardians.0.username": "ak-outpost"}, "Der Benutzername ist reserviert"),
        ({"children.0.kita_group": "weg"}, "Kita-Gruppe gibt es nicht mehr"),
    ],
)
def test_a_refused_value_can_be_corrected(
    staff_client: TestClient,
    family: str,
    approve: Approve,
    master_data: WatchedMasterData,
    database: Session,
    changes: dict[str, str],
    problem: str,
) -> None:
    master_data.create(person("old", "Olga.Alt", None))
    path = f"{LIST_PATH}/{family}"
    review = review_values(staff_client.get(path).text)

    refused = staff_client.post(f"{path}/approve", data=review | changes)

    assert refused.status_code == 409
    assert problem in refused.text
    assert changes.items() <= review_values(refused.text).items()
    assert read(database, family).state is ApplicationState.SUBMITTED
    assert len(master_data.records) == 1
    assert approve(family, {}) == 303
    assert read(database, family).state is ApplicationState.APPROVED


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("household_name", ""),
        ("guardians.0.username", ""),
        ("guardians.0.username", "Anna"),
        ("guardians.0.username", "anna..b"),
        ("guardians.0.username", "a" * 51),
        ("guardians.0.membership_since", "soon"),
        ("children.0.school_entry_year", "1999"),
        ("children.0.entry_date", "2025-06-06"),
    ],
)
def test_a_wrong_value_is_marked_and_kept(
    staff_client: TestClient,
    family: str,
    master_data: WatchedMasterData,
    name: str,
    value: str,
) -> None:
    path = f"{LIST_PATH}/{family}"
    review = review_values(staff_client.get(path).text)

    refused = staff_client.post(f"{path}/approve", data=review | {name: value})

    assert refused.status_code == 400
    assert f'id="{name}-error"' in refused.text
    assert review_values(refused.text)[name] == value
    assert master_data.records == {}


def test_known_emails_and_incomplete_persons_block(
    staff_client: TestClient,
    family: str,
    approve: Approve,
    master_data: WatchedMasterData,
) -> None:
    master_data.create(person("old", None, "Anna.Beispiel@Example.com"))
    master_data.incomplete_persons = ["Zeile 7: Udo Unfertig"]

    page = staff_client.get(f"{LIST_PATH}/{family}").text

    assert "gehört schon einer Person" in page
    assert "Zeile 7: Udo Unfertig" in page
    assert approve(family, {}) == 409


def test_a_possible_duplicate_only_warns(
    staff_client: TestClient,
    family: str,
    approve: Approve,
    master_data: WatchedMasterData,
) -> None:
    known = person("old", None, None)
    master_data.create(
        replace(
            known,
            first_name="ANNA",
            last_name="beispiel",
            birth_date=date(1990, 2, 3),
        )
    )

    page = staff_client.get(f"{LIST_PATH}/{family}").text

    assert "Steht vielleicht schon in den Stammdaten" in page
    assert approve(family, {}) == 303


def test_without_master_data_the_form_is_still_shown(
    staff_client: TestClient,
    family: str,
    approve: Approve,
    master_data: WatchedMasterData,
    database: Session,
) -> None:
    master_data.unreadable = True

    page = staff_client.get(f"{LIST_PATH}/{family}")

    assert page.status_code == 200
    assert "Die Stammdaten sind gerade nicht erreichbar" in page.text
    assert "Musterweg 1" in page.text
    assert approve(family, {}) == 503
    assert read(database, family).state is ApplicationState.SUBMITTED


def test_a_failed_approval_is_finished_on_a_later_day(
    staff_client: TestClient,
    family: str,
    approve: Approve,
    master_data: WatchedMasterData,
    database: Session,
    mailer: MemoryMailer,
    clock: StoppedClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    master_data.creates_before_failure = 3
    path = f"{LIST_PATH}/{family}"

    assert approve(family, {"household_name": "Haus Beispiel"}) == 303

    failed = read(database, family)
    assert failed.state is ApplicationState.APPROVAL_FAILED
    assert failed.payload is not None and failed.review is not None
    assert failed.failure is not None
    assert failed.failure.endswith(": MasterDataError")
    assert f"onboarding-{family}-" in failed.failure
    assert "anna.beispiel@example.com" not in failed.failure + service_log(caplog)
    assert len(master_data.records) == 3
    assert mailer.sent == []

    page = staff_client.get(path).text
    assert "Die Freigabe ist nicht fertig geworden" in page
    assert "Haus Beispiel" in page
    assert set(review_values(page)) == {"csrf_token"}
    assert "/reject" not in page
    token = {"csrf_token": form_token(staff_client, path)}
    assert staff_client.post(f"{path}/reject", data=token).status_code == 409

    clock.now += timedelta(days=3)
    staff_client.get("/admin/callback")
    master_data.creates_before_failure = None
    assert approve(family, {"household_name": "Something else"}) == 303

    assert read(database, family).state is ApplicationState.APPROVED
    assert len(master_data.records) == 8
    assert master_data.read(Household)[0].name == "Haus Beispiel"
    assert {each.since for each in master_data.read(Membership)} == {date(2027, 1, 8)}
    assert len(mailer.sent) == 2


def test_a_changed_record_stops_the_approval(
    family: str,
    approve: Approve,
    master_data: WatchedMasterData,
    database: Session,
) -> None:
    key = f"onboarding-{family}-household"
    master_data.create(Household(key, "Changed in Grist", None, None, None))

    assert approve(family, {}) == 303

    failure = read(database, family).failure
    assert failure is not None
    assert key in failure and failure.endswith(": RecordDiffers")
    assert len(master_data.records) == 1


def test_a_crash_leaves_an_application_that_can_be_finished(
    approvals: Approvals,
    family: str,
    approve: Approve,
    master_data: WatchedMasterData,
    database: Session,
    clock: StoppedClock,
) -> None:
    class Killed(BaseException):
        """What no handler of the service catches, like the end of the process."""

    payload = read(database, family).payload
    assert payload is not None
    form = ApplicationForm.model_validate_json(payload)
    master_data.creates_before_failure = 2
    master_data.error = Killed()

    with pytest.raises(Killed):
        fields = suggested_review(form, set(), clock.now.date())
        approvals.approve(family, fields, STAFF)

    interrupted = read(database, family)
    assert interrupted.state is ApplicationState.APPROVAL_FAILED
    assert interrupted.failure == "interrupted"
    master_data.creates_before_failure = None
    assert approve(family, {}) == 303
    assert len(master_data.records) == 8


def test_two_approvals_at_once_create_one_family(
    approvals: Approvals,
    family: str,
    master_data: WatchedMasterData,
    mailer: MemoryMailer,
    database: Session,
    clock: StoppedClock,
) -> None:
    payload = read(database, family).payload
    assert payload is not None
    form = ApplicationForm.model_validate_json(payload)
    together = threading.Barrier(2)

    def attempt() -> None:
        fields = suggested_review(form, set(), clock.now.date())
        together.wait()
        assert approvals.approve(family, fields, STAFF) is None

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert read(database, family).state is ApplicationState.APPROVED
    assert len(master_data.records) == 8
    assert len(mailer.sent) == 2


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_decision_deletes_what_the_family_entered(
    staff_client: TestClient,
    family: str,
    database: Session,
    settings: Settings,
    decision: str,
) -> None:
    def stored_bytes() -> bytes:
        folder = settings.database_path.parent
        return b"".join(
            path.read_bytes() for path in folder.glob(f"{settings.database_path.name}*")
        )

    secrets = [
        value.encode()
        for name, value in (FAMILY | SECOND_GUARDIAN).items()
        if name.endswith(("name", "email", "street", "phone", "note"))
    ]
    assert all(secret in stored_bytes() for secret in [*secrets, LABEL.encode()])
    path = f"{LIST_PATH}/{family}"
    review = review_values(staff_client.get(path).text)

    answer = staff_client.post(f"{path}/{decision}", data=review)

    assert answer.status_code == 303
    assert [secret for secret in secrets if secret in stored_bytes()] == []
    assert LABEL.encode() not in stored_bytes()
    application = read(database, family)
    assert application.payload is application.review is application.failure is None
    assert database.get_one(Invite, application.invite_id).label == ""


def test_a_rejection_writes_no_record_and_no_mail(
    staff_client: TestClient,
    family: str,
    database: Session,
    master_data: WatchedMasterData,
    mailer: MemoryMailer,
) -> None:
    path = f"{LIST_PATH}/{family}"
    token = {"csrf_token": form_token(staff_client, path)}

    assert staff_client.post(f"{path}/reject").status_code == 403
    assert staff_client.post(f"{path}/reject", data=token).status_code == 303

    assert read(database, family).state is ApplicationState.REJECTED
    assert master_data.records == {} and mailer.sent == []
    assert "Abgelehnt" in staff_client.get(path).text
    assert staff_client.post(f"{path}/reject", data=token).status_code == 409
    assert staff_client.post(f"{path}/approve", data=token).status_code == 303
    assert master_data.records == {}


def test_only_staff_reach_the_applications(client: TestClient, family: str) -> None:
    path = f"{LIST_PATH}/{family}"

    for page in (LIST_PATH, path):
        assert client.get(page).headers["Location"].startswith("/admin/login")
    for action in ("approve", "reject"):
        assert client.post(f"{path}/{action}").status_code in (401, 403)


def test_an_unknown_application_is_not_found(
    staff_client: TestClient, family: str
) -> None:
    token = {"csrf_token": form_token(staff_client, f"{LIST_PATH}/{family}")}

    assert staff_client.get(f"{LIST_PATH}/unknown").status_code == 404
    for action in ("approve", "reject"):
        answer = staff_client.post(f"{LIST_PATH}/unknown/{action}", data=token)
        assert answer.status_code == 404


def test_the_welcome_mail_is_for_those_with_a_login(
    family: str,
    approve: Approve,
    mailer: MemoryMailer,
    staff_client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    without = {"guardians.1.gets_login": "", "guardians.1.username": ""}

    assert approve(family, without) == 303

    (mail,) = mailer.sent
    assert mail["To"] == "anna.beispiel@example.com"
    assert mail["Subject"] == "Cocolores: Willkommen / Welcome"
    assert mail["Reply-To"] == "staff@example.com"
    text = mail.get_content()
    assert text.index("Welcome to Cocolores") < text.index("Willkommen bei Cocolores")
    assert text.count("anna.beispiel\n") == 2
    assert "https://auth.example.com/if/flow/default-recovery-flow/" in text
    page = staff_client.get(f"{LIST_PATH}/{family}").text
    assert "Elternteil 1: Willkommensmail verschickt" in page
    assert "Elternteil 2: Ohne Benutzerkonto" in page
    for name, value in (FAMILY | SECOND_GUARDIAN).items():
        if name.endswith(("name", "email", "street", "phone", "note")):
            assert value not in service_log(caplog)


def test_the_welcome_mails_leave_after_the_decision_is_stored(
    family: str,
    approve: Approve,
    mailer: MemoryMailer,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[ApplicationState, str | None]] = []

    def look(_message: EmailMessage) -> None:
        with session_factory(engine).begin() as session:
            application = session.get_one(Application, family)
            seen.append((application.state, application.payload))
            # The database is free: a slow mail server blocks nobody.
            session.get_one(Invite, application.invite_id).label = "written"

    monkeypatch.setattr(mailer, "send", look)

    assert approve(family, {}) == 303

    assert seen == [(ApplicationState.APPROVED, None)] * 2


def test_a_failed_welcome_mail_is_shown(
    family: str,
    approve: Approve,
    mailer: MemoryMailer,
    staff_client: TestClient,
    database: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mailer.broken = True

    assert approve(family, {}) == 303

    assert read(database, family).state is ApplicationState.APPROVED
    page = staff_client.get(f"{LIST_PATH}/{family}").text
    assert page.count("Die Willkommensmail konnte nicht verschickt werden") == 2
    assert (
        f"event=mail_failed mail=welcome application={family} guardian=1"
        " error=SMTPRecipientsRefused"
    ) in caplog.text


def test_housekeeping_deletes_old_unused_invites(
    engine: Engine, database: Session, family: str, clock: StoppedClock
) -> None:
    unused = create_invite(database, "Alt", 14, STAFF, clock.now).invite.id
    revoked = create_invite(database, "Alt", 14, STAFF, clock.now).invite.id
    assert revoke_invite(database, revoked, STAFF, clock.now)
    database.commit()
    sessions = session_factory(engine)

    clock.now += timedelta(days=44)
    assert housekeeping(engine, sessions, clock) == 0
    clock.now += timedelta(days=1)
    recent = create_invite(database, "Neu", 14, STAFF, clock.now).invite.id
    database.commit()
    assert housekeeping(engine, sessions, clock) == 2

    left = {invite.id: invite.state for invite in database.scalars(select(Invite))}
    assert unused not in left and revoked not in left
    used = read(database, family).invite_id
    assert left == {recent: InviteState.OPEN, used: InviteState.USED}


def test_an_error_of_master_data_is_not_the_text(
    staff_client: TestClient,
    family: str,
    master_data: WatchedMasterData,
    caplog: pytest.LogCaptureFixture,
) -> None:
    master_data.unreadable = True
    master_data.error = MasterDataError("Musterweg 1")

    staff_client.get(f"{LIST_PATH}/{family}")

    assert "event=master_data_unreadable" in caplog.text
    assert "Musterweg" not in service_log(caplog)

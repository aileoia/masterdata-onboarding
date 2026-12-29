"""Shared fixtures: compiled catalogues, settings and a client."""

from collections.abc import Iterator
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from smtplib import SMTPRecipientsRefused

import pytest
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from fastapi import FastAPI, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from masterdata.interface import MasterDataError
from masterdata.memory import MemoryMasterData
from masterdata.model import (
    AssociationSettings,
    LinkRecord,
    Person,
    Record,
    RecordKind,
)
from onboarding.app import create_app
from onboarding.database import database_url, open_engine, upgrade_database
from onboarding.i18n import LOCALE_DIRECTORY, Language
from onboarding.identity import Identity, LoginFailed
from onboarding.mail import SmtpSecurity, SmtpSettings
from onboarding.settings import Settings


@pytest.fixture(scope="session", autouse=True)
def compiled_catalogues() -> None:
    for language in Language:
        source = LOCALE_DIRECTORY / language / "LC_MESSAGES" / "messages.po"
        with source.open("rb") as readable:
            catalogue = read_po(readable, locale=language.value)
        with source.with_suffix(".mo").open("wb") as compiled:
            write_mo(compiled, catalogue)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        public_url="https://join.example.com",
        database_path=tmp_path / "onboarding.sqlite3",
        session_secret="a secret for tests only",
        oidc_issuer_url="https://auth.example.com/application/o/onboarding/",
        oidc_client_secret="another secret for tests only",
        privacy_policy_url="https://example.com/privacy",
        smtp=SmtpSettings("mail.example.com", 1025, SmtpSecurity.PLAIN),
        mail_from="onboarding@example.com",
        recovery_url="https://auth.example.com/if/flow/default-recovery-flow/",
        grist_url="https://data.example.com",
        grist_api_key="a third secret for tests only",
        notify_email="staff@example.com",
    )


class StoppedClock:
    """A clock that a test moves by hand."""

    def __init__(self) -> None:
        self.now = datetime(2027, 1, 8, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class FakeIdentityProvider:
    """Logs in whoever the test puts here, or fails when that is nobody."""

    def __init__(self) -> None:
        self.identity: Identity | None = Identity(
            "vera.vorstand",
            "Vera Vorstand",
            "vera@example.com",
            frozenset({"vorstand", "eltern"}),
        )

    async def start_login(self, _request: Request) -> Response:
        return RedirectResponse("https://auth.example.com/authorize")

    async def finish_login(self, _request: Request) -> Identity:
        if self.identity is None:
            raise LoginFailed("access_denied")
        return self.identity

    def logout_url(self) -> str:
        return "https://auth.example.com/end-session/"


class MemoryMailer:
    """Keeps the mails, or refuses them as a broken mail server would."""

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []
        self.broken = False

    def send(self, message: EmailMessage) -> None:
        if self.broken:
            raise SMTPRecipientsRefused(
                {"staff@example.com": (550, b"staff@example.com is unknown")}
            )
        self.sent.append(message)


@pytest.fixture
def mailer() -> MemoryMailer:
    return MemoryMailer()


class WatchedMasterData(MemoryMasterData):
    """Refuses what the service must never do, and fails when told to."""

    def __init__(self) -> None:
        super().__init__()
        self.creates_before_failure: int | None = None
        self.error: BaseException = MasterDataError("anna.beispiel@example.com")
        self.unreadable = False
        self.incomplete_persons: list[str] = []

    def read[R: Record](self, kind: type[R]) -> list[R]:
        if self.unreadable:
            raise self.error
        return super().read(kind)

    def incomplete(self, kind: RecordKind) -> list[str]:
        return self.incomplete_persons if kind is Person else []

    def create(self, record: Record) -> None:
        if self.creates_before_failure is not None:
            if self.creates_before_failure == 0:
                raise self.error
            self.creates_before_failure -= 1
        super().create(record)

    def update(self, record: Record) -> None:
        raise AssertionError("the service updated a record")

    def remove(self, record: LinkRecord) -> None:
        raise AssertionError("the service removed a record")

    def update_settings(self, settings: AssociationSettings) -> None:
        raise AssertionError("the service changed the settings")


@pytest.fixture
def master_data() -> WatchedMasterData:
    return WatchedMasterData()


@pytest.fixture
def clock() -> StoppedClock:
    return StoppedClock()


@pytest.fixture
def identity_provider() -> FakeIdentityProvider:
    return FakeIdentityProvider()


@pytest.fixture
def application(
    settings: Settings,
    identity_provider: FakeIdentityProvider,
    mailer: MemoryMailer,
    master_data: WatchedMasterData,
    clock: StoppedClock,
) -> FastAPI:
    upgrade_database(settings.database_path)
    return create_app(settings, identity_provider, mailer, lambda: master_data, clock)


@pytest.fixture
def client(application: FastAPI) -> Iterator[TestClient]:
    # The cookies are for https only, so the client has to use it as well.
    with TestClient(
        application,
        base_url="https://join.example.com",
        raise_server_exceptions=False,
        follow_redirects=False,
    ) as opened:
        yield opened


@pytest.fixture
def staff_client(client: TestClient) -> TestClient:
    """A client logged in as a member of the Vorstand."""
    assert client.get("/admin/callback").headers["Location"] == "/admin/"
    return client


@pytest.fixture
def database(application: FastAPI, settings: Settings) -> Iterator[Session]:
    """The application's database, looked at from outside."""
    engine = open_engine(database_url(settings.database_path))
    with Session(engine) as session:
        yield session
    engine.dispose()

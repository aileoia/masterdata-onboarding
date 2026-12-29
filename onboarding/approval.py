"""Approving and rejecting an application."""

import json
import logging
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import Engine, update
from sqlalchemy.orm import Session, sessionmaker

from masterdata.interface import MasterData
from masterdata.model import (
    RECORD_KINDS,
    Child,
    Guardianship,
    Household,
    Membership,
    Person,
    Record,
    VotingEligibility,
    describe,
    identity,
)
from onboarding.checks import (
    MasterDataFactory,
    Problem,
    blocking_problems,
    child_key,
    guardian_key,
    household_key,
    known_records,
)
from onboarding.clock import Clock
from onboarding.database import empty_write_ahead_log
from onboarding.forms import ApplicationForm, FormErrors
from onboarding.i18n import Language
from onboarding.mail import Mailer, WelcomeMails, send_welcome_mail
from onboarding.models import (
    Application,
    ApplicationState,
    Invite,
    WelcomeMailOutcome,
)
from onboarding.review import ReviewFields, ReviewForm, check_review, stored_fields

INTERRUPTED: str = "interrupted"

logger: logging.Logger = logging.getLogger(__name__)


class RecordDiffers(Exception):
    """A record with this identity exists, but with other content."""


@dataclass(frozen=True)
class Refusal:
    """Why an attempt ended before it wrote anything."""

    fields: ReviewFields
    errors: FormErrors = field(default_factory=dict)
    problems: Sequence[Problem] = ()
    master_data_missing: bool = False


@dataclass(frozen=True)
class Approved:
    """What the welcome mails need, once nothing of it is stored any more."""

    form: ApplicationForm
    review: ReviewForm
    language: Language


def family_records(
    application_id: str, form: ApplicationForm, review: ReviewForm
) -> list[Record]:
    household = household_key(application_id)
    records: list[Record] = [
        Household(
            key=household,
            name=review.household_name,
            street=form.household.street,
            postal_code=form.household.postal_code,
            city=form.household.city,
        )
    ]
    guardians: list[str] = []
    for number, (guardian, reviewed) in enumerate(
        zip(form.guardians, review.guardians, strict=True), start=1
    ):
        key = guardian_key(application_id, number)
        guardians.append(key)
        records.append(
            Person(
                key=key,
                first_name=guardian.first_name,
                last_name=guardian.last_name,
                birth_date=guardian.birth_date,
                household=household,
                email=guardian.email.lower(),
                phone=guardian.phone,
                username=reviewed.username if reviewed.gets_login else None,
                has_login_account=reviewed.gets_login,
                active=True,
                voting_eligibility=VotingEligibility.PARENT,
                staff_role=None,
                kita_group=None,
                iban=guardian.iban,
            )
        )
        records.append(Membership(key, guardian.membership, reviewed.membership_since))
    for number, (child, chosen) in enumerate(
        zip(form.children, review.children, strict=True), start=1
    ):
        key = child_key(application_id, number)
        records.append(
            Child(
                key=key,
                first_name=child.first_name,
                last_name=child.last_name,
                birth_date=child.birth_date,
                household=household,
                kita_group=chosen.kita_group,
                school_entry_year=chosen.school_entry_year,
                entry_date=chosen.entry_date,
                active=True,
            )
        )
        records += [Guardianship(guardian, key) for guardian in guardians]
    return records


@dataclass
class FamilyWriter:
    """Creates the missing records, and knows which one it is busy with."""

    master_data: MasterData
    records: Sequence[Record]
    current: str = ""

    def write(self) -> None:
        for kind in RECORD_KINDS:
            wanted = [record for record in self.records if type(record) is kind]
            if not wanted:
                continue
            self.current = describe(wanted[0])
            existing = {
                identity(record): record for record in self.master_data.read(kind)
            }
            for record in wanted:
                self.current = describe(record)
                known = existing.get(identity(record))
                if known is None:
                    self.master_data.create(record)
                elif known != record:
                    raise RecordDiffers


class Approvals:
    """One approval or rejection at a time; the service is a single process."""

    def __init__(
        self,
        engine: Engine,
        sessions: sessionmaker[Session],
        master_data: MasterDataFactory,
        mailer: Mailer,
        welcome_mails: WelcomeMails,
        clock: Clock,
    ) -> None:
        self.engine = engine
        self.sessions = sessions
        self.master_data = master_data
        self.mailer = mailer
        self.welcome_mails = welcome_mails
        self.clock = clock
        self.lock = threading.Lock()

    def approve(
        self, application_id: str, fields: ReviewFields, staff: str
    ) -> Refusal | None:
        """None when nothing had to be refused; the application says the rest."""
        with self.lock:
            outcome = self.attempt(application_id, fields, staff)
        if isinstance(outcome, Approved):
            self.send_welcome_mails(application_id, outcome)
            return None
        return outcome

    def attempt(
        self, application_id: str, fields: ReviewFields, staff: str
    ) -> Refusal | Approved | None:
        with self.sessions() as session:
            application = session.get_one(Application, application_id)
        if application.payload is None:
            return None  # Decided while this attempt waited.
        form = ApplicationForm.model_validate_json(application.payload)
        checked: ReviewForm | FormErrors
        if application.review is None:
            checked = check_review(fields, form)
        else:
            checked = ReviewForm.model_validate_json(application.review)
            fields = stored_fields(checked)
        if not isinstance(checked, ReviewForm):
            return Refusal(fields, errors=checked)
        known = known_records(self.master_data, application_id)
        if known is None:
            return Refusal(fields, master_data_missing=True)
        problems = blocking_problems(form, checked, known)
        if problems:
            return Refusal(fields, problems=problems)
        if application.review is None:
            self.store_review(application_id, checked)
        records = family_records(application_id, form, checked)
        if not self.write(application_id, records, staff):
            return None
        self.finish(application_id, ApplicationState.APPROVED, staff, records)
        return Approved(form, checked, application.language)

    def store_review(self, application_id: str, review: ReviewForm) -> None:
        """From here on the application can only be approved, never rejected."""
        with self.sessions.begin() as session:
            session.execute(
                update(Application)
                .where(
                    Application.id == application_id,
                    Application.state == ApplicationState.SUBMITTED,
                )
                .values(
                    state=ApplicationState.APPROVAL_FAILED,
                    review=review.model_dump_json(),
                    failure=INTERRUPTED,
                )
            )

    def write(self, application_id: str, records: Sequence[Record], staff: str) -> bool:
        writer: FamilyWriter | None = None
        try:
            writer = FamilyWriter(self.master_data(), records)
            writer.write()
        # Whatever it was: the application must say that it is unfinished. The
        # text of an error may hold a value of the form, so only its class.
        except Exception as error:
            current = writer.current if writer is not None else "master data"
            failure = f"{current}: {type(error).__name__}"
            with self.sessions.begin() as session:
                session.get_one(Application, application_id).failure = failure
            logger.error(
                'event=approval_failed application=%s staff=%s record="%s" error=%s',
                application_id,
                staff,
                current,
                type(error).__name__,
            )
            return False
        return True

    def reject(self, application_id: str, staff: str) -> bool:
        """False when it is not in state submitted (any more)."""
        with self.lock:
            with self.sessions() as session:
                state = session.get_one(Application, application_id).state
            if state is not ApplicationState.SUBMITTED:
                return False
            self.finish(application_id, ApplicationState.REJECTED, staff, [])
        return True

    def finish(
        self,
        application_id: str,
        state: ApplicationState,
        staff: str,
        records: Sequence[Record],
    ) -> None:
        """Store the decision and delete everything the family entered."""
        with self.sessions.begin() as session:
            application = session.get_one(Application, application_id)
            application.state = state
            application.decided_by = staff
            application.decided_at = self.clock()
            application.created_keys = json.dumps(
                [describe(record) for record in records]
            )
            application.payload = None
            application.review = None
            application.failure = None
            session.get_one(Invite, application.invite_id).label = ""
        empty_write_ahead_log(self.engine)
        logger.info(
            "event=application_%s application=%s staff=%s records=%s",
            state,
            application_id,
            staff,
            len(records),
        )

    def send_welcome_mails(self, application_id: str, approved: Approved) -> None:
        outcomes: dict[str, WelcomeMailOutcome] = {}
        for number, (guardian, reviewed) in enumerate(
            zip(approved.form.guardians, approved.review.guardians, strict=True),
            start=1,
        ):
            if reviewed.username is None:
                outcomes[str(number)] = WelcomeMailOutcome.NO_LOGIN
                continue
            message = self.welcome_mails.message(
                guardian.email, reviewed.username, approved.language
            )
            sent = send_welcome_mail(self.mailer, message, application_id, number)
            outcomes[str(number)] = (
                WelcomeMailOutcome.SENT if sent else WelcomeMailOutcome.FAILED
            )
        with self.sessions.begin() as session:
            application = session.get_one(Application, application_id)
            application.welcome_mail = json.dumps(outcomes)

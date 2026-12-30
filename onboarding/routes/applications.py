"""The staff pages about applications: list, review, approve and reject."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, ClassVar

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import TypeAdapter
from sqlalchemy.orm import Session, sessionmaker
from starlette.datastructures import FormData

from masterdata.model import KitaGroup
from onboarding.applications import decided_applications, pending_applications
from onboarding.approval import Approvals, Refusal
from onboarding.checks import (
    MasterDataFactory,
    Problem,
    blocking_problems,
    known_records,
    possible_duplicates,
    taken_usernames,
)
from onboarding.clock import Clock, local_today
from onboarding.forms import (
    MEMBERSHIP_OPTIONS,
    ApplicationForm,
    FormErrors,
    submitted_form,
)
from onboarding.i18n import message_id
from onboarding.identity import StaffGate
from onboarding.models import Application, ApplicationState, WelcomeMailOutcome
from onboarding.pages import Page, Pages
from onboarding.review import (
    LATEST_SCHOOL_ENTRY_YEAR,
    ReviewFields,
    ReviewForm,
    check_review,
    read_review,
    stored_fields,
    suggested_review,
)

LIST_PATH: str = "/admin/applications"
STATE_NAMES: dict[ApplicationState, str] = {
    ApplicationState.SUBMITTED: message_id("state.submitted"),
    ApplicationState.APPROVAL_FAILED: message_id("state.approval_failed"),
    ApplicationState.APPROVED: message_id("state.approved"),
    ApplicationState.REJECTED: message_id("state.rejected"),
}
OUTCOME_NAMES: dict[WelcomeMailOutcome, str] = {
    WelcomeMailOutcome.SENT: message_id("welcome_mail.sent"),
    WelcomeMailOutcome.FAILED: message_id("welcome_mail.failed"),
    WelcomeMailOutcome.NO_LOGIN: message_id("welcome_mail.no_login"),
}
OUTCOMES: TypeAdapter[dict[str, WelcomeMailOutcome]] = TypeAdapter(
    dict[str, WelcomeMailOutcome]
)
RECORDS: TypeAdapter[list[str]] = TypeAdapter(list[str])


@dataclass(frozen=True)
class PendingApplication:
    application: Application
    family: str


@dataclass(frozen=True)
class ApplicationsPage(Page):
    template: ClassVar[str] = "admin/applications.html"
    pending: Sequence[PendingApplication]
    decided: Sequence[Application]
    state_names: ClassVar[Mapping[ApplicationState, str]] = STATE_NAMES


@dataclass(frozen=True)
class ReviewPage(Page):
    """An application that waits for a decision."""

    template: ClassVar[str] = "admin/review.html"
    application: Application
    form: ApplicationForm
    review: ReviewFields
    errors: FormErrors
    problems: Sequence[Problem]
    warnings: Sequence[Problem]
    kita_groups: Sequence[KitaGroup]
    master_data_missing: bool
    membership_names: ClassVar[Mapping[str, str]] = {
        option.status: option.name for option in MEMBERSHIP_OPTIONS
    }
    latest_school_entry_year: ClassVar[int] = LATEST_SCHOOL_ENTRY_YEAR

    @property
    def is_editable(self) -> bool:
        """Once the staff's values are stored, every attempt uses them."""
        return self.application.state is ApplicationState.SUBMITTED


@dataclass(frozen=True)
class DecidedPage(Page):
    template: ClassVar[str] = "admin/decided.html"
    application: Application
    records: Sequence[str]
    welcome_mails: Mapping[str, WelcomeMailOutcome]
    state_names: ClassVar[Mapping[ApplicationState, str]] = STATE_NAMES
    outcome_names: ClassVar[Mapping[WelcomeMailOutcome, str]] = OUTCOME_NAMES


def family_name(application: Application) -> str:
    if application.payload is None:
        return ""
    form = ApplicationForm.model_validate_json(application.payload)
    return ", ".join(
        f"{guardian.first_name} {guardian.last_name}" for guardian in form.guardians
    )


def applications_router(
    pages: Pages,
    sessions: sessionmaker[Session],
    master_data: MasterDataFactory,
    approvals: Approvals,
    gate: StaffGate,
    clock: Clock,
) -> APIRouter:
    router = APIRouter()

    def load(application_id: str) -> Application:
        with sessions() as session:
            application = session.get(Application, application_id)
        if application is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        return application

    def see(application: Application) -> RedirectResponse:
        return RedirectResponse(
            f"{LIST_PATH}/{application.id}", status.HTTP_303_SEE_OTHER
        )

    def review_page(
        application: Application, payload: str, refusal: Refusal | None
    ) -> ReviewPage:
        form = ApplicationForm.model_validate_json(payload)
        known = known_records(master_data, application.id)
        taken = set() if known is None else taken_usernames(known)
        if refusal is not None:
            fields = refusal.fields
        elif application.review is not None:
            stored = ReviewForm.model_validate_json(application.review)
            fields = stored_fields(stored)
        else:
            fields = suggested_review(form, taken, local_today(clock))
        problems: Sequence[Problem] = ()
        errors: FormErrors = {} if refusal is None else refusal.errors
        if refusal is not None and refusal.problems:
            problems = refusal.problems
        elif known is not None:
            checked = check_review(fields, form)
            if isinstance(checked, ReviewForm):
                problems = blocking_problems(form, checked, known)
            elif refusal is None:
                # A suggestion can break a rule, such as a very long name.
                errors = checked
        return ReviewPage(
            application=application,
            form=form,
            review=fields,
            errors=errors,
            problems=problems,
            warnings=[] if known is None else possible_duplicates(form, known),
            kita_groups=[] if known is None else known.kita_groups,
            master_data_missing=known is None
            or (refusal is not None and refusal.master_data_missing),
        )

    @router.get(LIST_PATH)
    def show_list(request: Request) -> Response:
        with sessions() as session:
            page = ApplicationsPage(
                pending=[
                    PendingApplication(application, family_name(application))
                    for application in pending_applications(session)
                ],
                decided=decided_applications(session, clock()),
            )
        return pages.render(request, page)

    @router.get(f"{LIST_PATH}/{{application_id}}")
    def show(request: Request, application_id: str) -> Response:
        application = load(application_id)
        if application.payload is not None:
            page = review_page(application, application.payload, None)
            return pages.render(request, page)
        return pages.render(
            request,
            DecidedPage(
                application,
                RECORDS.validate_json(application.created_keys or "[]"),
                OUTCOMES.validate_json(application.welcome_mail or "{}"),
            ),
        )

    @router.post(f"{LIST_PATH}/{{application_id}}/approve")
    def approve(
        request: Request,
        application_id: str,
        submitted: Annotated[FormData, Depends(submitted_form)],
    ) -> Response:
        staff = gate.staff(request)
        application = load(application_id)
        if application.payload is None:
            return see(application)
        form = ApplicationForm.model_validate_json(application.payload)
        refusal = approvals.approve(
            application_id, read_review(submitted, form), staff.username
        )
        if refusal is None:
            return see(application)
        application = load(application_id)
        if application.payload is None:
            return see(application)
        page = review_page(application, application.payload, refusal)
        if refusal.errors:
            return pages.render(request, page, status.HTTP_400_BAD_REQUEST)
        if refusal.master_data_missing:
            return pages.render(request, page, status.HTTP_503_SERVICE_UNAVAILABLE)
        return pages.render(request, page, status.HTTP_409_CONFLICT)

    @router.post(f"{LIST_PATH}/{{application_id}}/reject")
    def reject(request: Request, application_id: str) -> Response:
        staff = gate.staff(request)
        application = load(application_id)
        if not approvals.reject(application_id, staff.username):
            raise HTTPException(status.HTTP_409_CONFLICT)
        return see(application)

    return router

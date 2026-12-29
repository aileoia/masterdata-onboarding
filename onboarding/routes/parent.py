"""The pages of the parents: the form behind an invite link."""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated, ClassVar

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session, sessionmaker
from starlette.background import BackgroundTask
from starlette.datastructures import FormData

from onboarding.applications import StoredApplication, store_application
from onboarding.clock import LOCAL_TIME, Clock
from onboarding.forms import (
    MAXIMUM_ADDRESS_LENGTH,
    MAXIMUM_CHILDREN,
    MAXIMUM_NAME_LENGTH,
    MAXIMUM_NOTE_LENGTH,
    MEMBERSHIP_OPTIONS,
    ApplicationForm,
    FormErrors,
    FormFields,
    MembershipOption,
    check_form,
    read_fields,
)
from onboarding.i18n import request_language
from onboarding.invites import find_open_invite
from onboarding.mail import Mailer, Notification, send_notification
from onboarding.pages import Page, Pages
from onboarding.settings import Settings

REMOVE_CHILD: re.Pattern[str] = re.compile("remove_child:([0-5])")


@dataclass(frozen=True)
class FormPage(Page):
    template: ClassVar[str] = "parent/form.html"
    fields: FormFields
    today: date
    privacy_policy_url: str
    errors: FormErrors = field(default_factory=dict)
    membership_options: ClassVar[tuple[MembershipOption, ...]] = MEMBERSHIP_OPTIONS
    maximum_children: ClassVar[int] = MAXIMUM_CHILDREN
    maximum_name_length: ClassVar[int] = MAXIMUM_NAME_LENGTH
    maximum_address_length: ClassVar[int] = MAXIMUM_ADDRESS_LENGTH
    maximum_note_length: ClassVar[int] = MAXIMUM_NOTE_LENGTH


@dataclass(frozen=True)
class ClosedLinkPage(Page):
    template: ClassVar[str] = "parent/closed_link.html"


@dataclass(frozen=True)
class ThanksPage(Page):
    template: ClassVar[str] = "parent/thanks.html"


async def submitted_form(request: Request) -> FormData:
    return await request.form()


def parent_router(
    settings: Settings,
    pages: Pages,
    sessions: sessionmaker[Session],
    mailer: Mailer,
    clock: Clock,
) -> APIRouter:
    router = APIRouter()

    def today() -> date:
        return clock().astimezone(LOCAL_TIME).date()

    def closed_link(request: Request) -> Response:
        # The same for unknown, used, expired and revoked links.
        return pages.render(request, ClosedLinkPage(), status.HTTP_404_NOT_FOUND)

    def is_open(token: str) -> bool:
        with sessions() as session:
            return find_open_invite(session, token, clock()) is not None

    def form_page(fields: FormFields, errors: FormErrors) -> FormPage:
        return FormPage(fields, today(), settings.privacy_policy_url, errors)

    def notification(stored: StoredApplication) -> BackgroundTask | None:
        if settings.notify_email is None:
            return None
        return BackgroundTask(
            send_notification,
            mailer,
            Notification(
                sender=settings.mail_from,
                recipient=settings.notify_email,
                association_name=settings.association_name,
                application_id=stored.id,
                invite_label=stored.invite_label,
                link=f"{settings.public_url}/admin/applications/{stored.id}",
            ),
        )

    @router.get("/i/{token}")
    def show_form(request: Request, token: str) -> Response:
        if not is_open(token):
            return closed_link(request)
        return pages.render(request, form_page(FormFields(), {}))

    @router.post("/i/{token}")
    def submit_form(
        request: Request,
        token: str,
        form: Annotated[FormData, Depends(submitted_form)],
    ) -> Response:
        if not is_open(token):
            return closed_link(request)
        fields = read_fields(form)
        action = form.get("action")
        if action != "submit":
            # Also the language buttons, which only show the form again.
            if action == "add_child":
                fields.add_child()
            elif isinstance(action, str) and (found := REMOVE_CHILD.fullmatch(action)):
                fields.remove_child(int(found[1]))
            return pages.render(request, form_page(fields, {}))
        checked = check_form(fields, today())
        if not isinstance(checked, ApplicationForm):
            refused = form_page(fields, checked)
            return pages.render(request, refused, status.HTTP_400_BAD_REQUEST)
        language = request_language(request)
        with sessions() as session:
            stored = store_application(session, token, checked, language, clock())
        if stored is None:
            return closed_link(request)
        response = pages.render(request, ThanksPage())
        # After the answer: a slow mail server must not hold up the parents.
        response.background = notification(stored)
        return response

    return router

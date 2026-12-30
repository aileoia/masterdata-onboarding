"""The staff pages: login, the overview and the invites."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, ClassVar

from fastapi import APIRouter, Form, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from markupsafe import Markup
from sqlalchemy.orm import Session, sessionmaker

from onboarding.applications import pending_applications
from onboarding.clock import Clock
from onboarding.forms import FormErrors
from onboarding.i18n import message_id
from onboarding.identity import (
    CALLBACK_PATH,
    LOGIN_PATH,
    IdentityProvider,
    StaffGate,
)
from onboarding.invites import (
    MAXIMUM_DAYS,
    MAXIMUM_LABEL_LENGTH,
    MINIMUM_DAYS,
    closed_invites,
    create_invite,
    open_invites,
    revoke_invite,
)
from onboarding.models import Invite
from onboarding.pages import Page, Pages
from onboarding.qr import qr_code
from onboarding.settings import Settings

OVERVIEW_PATH: str = "/admin/"


@dataclass(frozen=True)
class OverviewPage(Page):
    template: ClassVar[str] = "admin/overview.html"
    staff_name: str
    pending_applications: int
    open_invites: Sequence[Invite]
    closed_invites: Sequence[Invite]


@dataclass(frozen=True)
class NewInvitePage(Page):
    template: ClassVar[str] = "admin/new_invite.html"
    days: str
    label: str = ""
    # The text id of the error of a field, by its name.
    errors: FormErrors = field(default_factory=dict)
    minimum_days: ClassVar[int] = MINIMUM_DAYS
    maximum_days: ClassVar[int] = MAXIMUM_DAYS
    maximum_label_length: ClassVar[int] = MAXIMUM_LABEL_LENGTH


@dataclass(frozen=True)
class CreatedInvitePage(Page):
    template: ClassVar[str] = "admin/created_invite.html"
    invite: Invite
    link: str
    qr_code: Markup


def invite_errors(label: str, days: str) -> FormErrors:
    errors: FormErrors = {}
    if len(label) > MAXIMUM_LABEL_LENGTH:
        errors["label"] = message_id("error.label_too_long")
    if (
        not re.fullmatch("[0-9]{1,3}", days)
        or not MINIMUM_DAYS <= int(days) <= MAXIMUM_DAYS
    ):
        errors["days"] = message_id("error.days_outside_limits")
    return errors


def see_other(address: str) -> RedirectResponse:
    return RedirectResponse(address, status.HTTP_303_SEE_OTHER)


def admin_router(
    settings: Settings,
    pages: Pages,
    sessions: sessionmaker[Session],
    identity_provider: IdentityProvider,
    gate: StaffGate,
    clock: Clock,
) -> APIRouter:
    router = APIRouter()

    @router.get(LOGIN_PATH)
    async def login(request: Request) -> Response:
        return await identity_provider.start_login(request)

    @router.get(CALLBACK_PATH)
    async def callback(request: Request) -> Response:
        gate.admit(request, await identity_provider.finish_login(request))
        return see_other(OVERVIEW_PATH)

    @router.post("/admin/logout")
    def logout(request: Request) -> Response:
        request.session.clear()
        return see_other(identity_provider.logout_url())

    @router.get(OVERVIEW_PATH)
    def overview(request: Request) -> Response:
        staff = gate.staff(request)
        now = clock()
        with sessions() as session:
            page = OverviewPage(
                staff_name=staff.name or staff.username,
                pending_applications=len(pending_applications(session)),
                open_invites=open_invites(session, now),
                closed_invites=closed_invites(session, now),
            )
        return pages.render(request, page)

    @router.get("/admin/invites/new")
    def new_invite(request: Request) -> Response:
        page = NewInvitePage(days=str(settings.invite_default_days))
        return pages.render(request, page)

    @router.post("/admin/invites/new")
    def make_invite(
        request: Request,
        label: Annotated[str, Form()] = "",
        days: Annotated[str, Form()] = "",
    ) -> Response:
        staff = gate.staff(request)
        label, days = label.strip(), days.strip()
        errors = invite_errors(label, days)
        if errors:
            refused = NewInvitePage(days, label, errors)
            return pages.render(request, refused, status.HTTP_400_BAD_REQUEST)
        with sessions() as session:
            created = create_invite(session, label, int(days), staff.username, clock())
        link = f"{settings.public_url}/i/{created.token}"
        # Only this answer shows the link; no address leads to it again.
        page = CreatedInvitePage(created.invite, link, qr_code(link))
        return pages.render(request, page)

    @router.post("/admin/invites/{invite_id}/revoke")
    def revoke(request: Request, invite_id: str) -> Response:
        staff = gate.staff(request)
        with sessions() as session:
            if session.get(Invite, invite_id) is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND)
            # Used or expired in the meantime: the overview shows it.
            revoke_invite(session, invite_id, staff.username, clock())
        return see_other(OVERVIEW_PATH)

    return router

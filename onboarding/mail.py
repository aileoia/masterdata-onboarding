"""Mails: how they are sent, and what they say."""

import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from enum import StrEnum
from typing import Protocol

from onboarding.i18n import Language, message_id, text_in

SECONDS: float = 10.0

logger: logging.Logger = logging.getLogger(__name__)


class SmtpSecurity(StrEnum):
    SSL = "ssl"
    STARTTLS = "starttls"
    # Neither encryption nor a login: only for a mail catcher.
    PLAIN = "plain"


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    security: SmtpSecurity
    user: str = ""
    password: str = field(default="", repr=False)


class Mailer(Protocol):
    def send(self, message: EmailMessage) -> None:
        """Send one mail; raises OSError when that fails."""
        ...


class SmtpMailer:
    def __init__(self, settings: SmtpSettings) -> None:
        self.settings = settings

    def connect(self) -> smtplib.SMTP:
        host, port = self.settings.host, self.settings.port
        context = ssl.create_default_context()
        if self.settings.security is SmtpSecurity.SSL:
            return smtplib.SMTP_SSL(host, port, timeout=SECONDS, context=context)
        server = smtplib.SMTP(host, port, timeout=SECONDS)
        if self.settings.security is SmtpSecurity.STARTTLS:
            try:
                server.starttls(context=context)
            except OSError:
                server.close()
                raise
        return server

    def send(self, message: EmailMessage) -> None:
        with self.connect() as server:
            if self.settings.security is not SmtpSecurity.PLAIN:
                server.login(self.settings.user, self.settings.password)
            server.send_message(message)


@dataclass(frozen=True)
class Notification:
    """Tells the staff that an application waits; it names nobody."""

    sender: str
    recipient: str
    association_name: str
    application_id: str
    invite_label: str
    link: str

    def message(self) -> EmailMessage:
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = self.recipient
        message["Subject"] = (
            f"{self.association_name}: Neuer Aufnahmeantrag"
            " / New membership application"
        )
        paragraphs: list[str] = []
        for language in Language:
            label = self.invite_label or text_in(
                language, message_id("invite.without_label")
            )
            paragraphs.append(
                text_in(language, message_id("mail.notification.text"))
                + f"\n{text_in(language, message_id('mail.notification.invite'))}"
                + f" {label}\n"
            )
        message.set_content("\n".join([*paragraphs, self.link]) + "\n")
        return message


@dataclass(frozen=True)
class WelcomeMails:
    """Tells a guardian the username and how to set the first password."""

    sender: str
    reply_to: str | None
    association_name: str
    recovery_url: str

    def message(self, address: str, username: str, first: Language) -> EmailMessage:
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = address
        if self.reply_to is not None:
            message["Reply-To"] = self.reply_to
        message["Subject"] = f"{self.association_name}: Willkommen / Welcome"
        languages = [first, *(other for other in Language if other is not first)]
        texts = [
            text_in(language, message_id("mail.welcome.text")).format(
                association=self.association_name,
                username=username,
                address=self.recovery_url,
            )
            for language in languages
        ]
        message.set_content("\n----------\n\n".join(texts))
        return message


def was_sent(mailer: Mailer, message: EmailMessage, subject: str) -> bool:
    """Send a mail; a failure is only logged, what it tells has happened."""
    try:
        mailer.send(message)
    except OSError as error:
        # The class only: the message of the error may hold the address.
        logger.error("event=mail_failed %s error=%s", subject, type(error).__name__)
        return False
    logger.info("event=mail_sent %s", subject)
    return True


def send_notification(mailer: Mailer, notification: Notification) -> None:
    subject = f"mail=notification application={notification.application_id}"
    was_sent(mailer, notification.message(), subject)


def send_welcome_mail(
    mailer: Mailer, message: EmailMessage, application_id: str, guardian: int
) -> bool:
    subject = f"mail=welcome application={application_id} guardian={guardian}"
    return was_sent(mailer, message, subject)

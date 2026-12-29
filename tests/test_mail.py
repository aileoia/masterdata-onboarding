"""The SMTP mailer against a small mail server on this machine."""

import socketserver
from collections.abc import Iterator
from email.message import EmailMessage
from threading import Thread

import pytest

from onboarding.mail import SmtpMailer, SmtpSecurity, SmtpSettings


class MailCatcher(socketserver.ThreadingTCPServer):
    """Speaks just enough SMTP to take a mail; offers no encryption."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Conversation)
        self.commands: list[str] = []
        self.content = ""

    @property
    def port(self) -> int:
        return int(self.server_address[1])


class Conversation(socketserver.StreamRequestHandler):
    def answer(self, line: str) -> None:
        self.wfile.write(f"{line}\r\n".encode())

    def handle(self) -> None:
        assert isinstance(self.server, MailCatcher)
        self.answer("220 catcher")
        while line := self.rfile.readline().decode(errors="replace").strip():
            command = line.partition(" ")[0].upper()
            self.server.commands.append(command)
            if command == "DATA":
                self.answer("354 go on")
                while (part := self.rfile.readline()) != b".\r\n":
                    self.server.content += part.decode()
            self.answer("221 bye" if command == "QUIT" else "250 fine")
            if command == "QUIT":
                return


@pytest.fixture
def catcher() -> Iterator[MailCatcher]:
    with MailCatcher() as server:
        Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


@pytest.fixture
def message() -> EmailMessage:
    message = EmailMessage()
    message["From"] = "onboarding@example.com"
    message["To"] = "staff@example.com"
    message["Subject"] = "Hello"
    message.set_content("A new application")
    return message


def test_a_mail_catcher_gets_the_mail_without_a_login(
    catcher: MailCatcher, message: EmailMessage
) -> None:
    settings = SmtpSettings("127.0.0.1", catcher.port, SmtpSecurity.PLAIN)

    SmtpMailer(settings).send(message)

    assert "A new application" in catcher.content
    assert "AUTH" not in catcher.commands


@pytest.mark.parametrize("security", [SmtpSecurity.SSL, SmtpSecurity.STARTTLS])
def test_nothing_is_sent_to_a_server_without_encryption(
    catcher: MailCatcher, message: EmailMessage, security: SmtpSecurity
) -> None:
    settings = SmtpSettings("127.0.0.1", catcher.port, security, "user", "password")

    with pytest.raises(OSError):
        SmtpMailer(settings).send(message)

    assert catcher.content == ""
    assert "AUTH" not in catcher.commands

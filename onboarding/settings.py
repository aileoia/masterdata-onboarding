"""The settings of the service, read from the environment once at start."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from onboarding.invites import MAXIMUM_DAYS, MINIMUM_DAYS
from onboarding.mail import SmtpSecurity, SmtpSettings


class SettingsError(Exception):
    """A setting is missing or not usable; the message names it."""


@dataclass(frozen=True)
class Settings:
    public_url: str
    """The service's own address, without a slash at the end."""
    database_path: Path
    session_secret: str = field(repr=False)
    oidc_issuer_url: str
    """Authentik's address of our application, with a slash at the end."""
    oidc_client_secret: str = field(repr=False)
    privacy_policy_url: str
    smtp: SmtpSettings
    mail_from: str
    recovery_url: str
    """Where a guardian sets the first password, at Authentik."""
    grist_url: str
    grist_api_key: str = field(repr=False)
    grist_document: str = "stammdaten"
    notify_email: str | None = None
    """Who is told about a new application; nobody when it is empty."""
    association_name: str = "Cocolores"
    oidc_client_id: str = "masterdata-onboarding"
    allowed_groups: frozenset[str] = frozenset({"vorstand", "ag-technik"})
    """Who may open the staff pages."""
    invite_default_days: int = 14
    log_level: str = "INFO"

    @property
    def secure_cookies(self) -> bool:
        return not self.public_url.startswith("http://localhost")


def required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name, "").strip()
    if not value:
        raise SettingsError(f"{name} is not set")
    return value


def optional(environment: Mapping[str, str], name: str, default: str) -> str:
    return environment.get(name, "").strip() or default


def secret(environment: Mapping[str, str], name: str, default: str) -> str:
    """The stripped content of the file the setting names."""
    path = Path(optional(environment, name, default))
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise SettingsError(f"{name}: cannot read {path} ({error.strerror})") from error
    if not value:
        raise SettingsError(f"{name}: {path} is empty")
    return value


def public_url(environment: Mapping[str, str]) -> str:
    value = required(environment, "PUBLIC_URL").rstrip("/")
    if not value.startswith(("https://", "http://localhost")):
        raise SettingsError(
            "PUBLIC_URL must start with https:// (or http://localhost for development)"
        )
    return value


def log_level(environment: Mapping[str, str]) -> str:
    value = optional(environment, "LOG_LEVEL", "INFO").upper()
    if value not in logging.getLevelNamesMapping():
        raise SettingsError(f"LOG_LEVEL: {value} is not a log level")
    return value


def oidc_issuer_url(environment: Mapping[str, str]) -> str:
    value = required(environment, "OIDC_ISSUER_URL").rstrip("/")
    if not value.startswith("https://"):
        raise SettingsError("OIDC_ISSUER_URL must start with https://")
    return f"{value}/"


def allowed_groups(environment: Mapping[str, str]) -> frozenset[str]:
    value = optional(environment, "ALLOWED_GROUPS", "vorstand,ag-technik")
    groups = frozenset(name.strip() for name in value.split(",")) - {""}
    if not groups:
        raise SettingsError("ALLOWED_GROUPS names no group")
    return groups


def invite_default_days(environment: Mapping[str, str]) -> int:
    value = optional(environment, "INVITE_DEFAULT_DAYS", "14")
    if not value.isdecimal() or not MINIMUM_DAYS <= int(value) <= MAXIMUM_DAYS:
        raise SettingsError(
            f"INVITE_DEFAULT_DAYS must be from {MINIMUM_DAYS} to {MAXIMUM_DAYS}"
        )
    return int(value)


def privacy_policy_url(environment: Mapping[str, str]) -> str:
    value = required(environment, "PRIVACY_POLICY_URL")
    # It becomes a link on the form, so not javascript: or the like.
    if not value.startswith(("https://", "http://localhost")):
        raise SettingsError("PRIVACY_POLICY_URL must start with https://")
    return value


def recovery_url(environment: Mapping[str, str]) -> str:
    value = required(environment, "AUTHENTIK_RECOVERY_URL")
    if not value.startswith("https://"):
        raise SettingsError("AUTHENTIK_RECOVERY_URL must start with https://")
    return value


def grist_url(environment: Mapping[str, str]) -> str:
    value = required(environment, "GRIST_URL").rstrip("/")
    # http inside the server's own network, where the gate is.
    if not value.startswith(("http://", "https://")):
        raise SettingsError("GRIST_URL must start with http:// or https://")
    return value


def smtp_settings(environment: Mapping[str, str]) -> SmtpSettings:
    host = required(environment, "SMTP_HOST")
    port = optional(environment, "SMTP_PORT", "465")
    if not port.isdecimal():
        raise SettingsError("SMTP_PORT must be a number")
    security = optional(environment, "SMTP_SECURITY", SmtpSecurity.SSL)
    if security not in set(SmtpSecurity):
        raise SettingsError(f"SMTP_SECURITY must be one of {', '.join(SmtpSecurity)}")
    if security == SmtpSecurity.PLAIN:
        return SmtpSettings(host, int(port), SmtpSecurity.PLAIN)
    return SmtpSettings(
        host,
        int(port),
        SmtpSecurity(security),
        required(environment, "SMTP_USER"),
        secret(environment, "SMTP_PASSWORD_FILE", "/run/secrets/smtp_password"),
    )


def database_path(environment: Mapping[str, str]) -> Path:
    return Path(optional(environment, "DATABASE_PATH", "/data/onboarding.sqlite3"))


def load_settings(environment: Mapping[str, str]) -> Settings:
    return Settings(
        public_url=public_url(environment),
        database_path=database_path(environment),
        session_secret=secret(
            environment, "SESSION_SECRET_FILE", "/run/secrets/session_secret"
        ),
        oidc_issuer_url=oidc_issuer_url(environment),
        oidc_client_id=optional(environment, "OIDC_CLIENT_ID", "masterdata-onboarding"),
        oidc_client_secret=secret(
            environment, "OIDC_CLIENT_SECRET_FILE", "/run/secrets/oidc_client_secret"
        ),
        privacy_policy_url=privacy_policy_url(environment),
        smtp=smtp_settings(environment),
        mail_from=required(environment, "MAIL_FROM"),
        recovery_url=recovery_url(environment),
        grist_url=grist_url(environment),
        grist_api_key=secret(
            environment, "GRIST_API_KEY_FILE", "/run/secrets/grist_api_key"
        ),
        grist_document=optional(environment, "GRIST_DOCUMENT", "stammdaten"),
        notify_email=optional(environment, "NOTIFY_EMAIL", "") or None,
        association_name=optional(environment, "ASSOCIATION_NAME", "Cocolores"),
        allowed_groups=allowed_groups(environment),
        invite_default_days=invite_default_days(environment),
        log_level=log_level(environment),
    )

from pathlib import Path

import pytest

from masterdata.grist import GristMasterData
from onboarding.__main__ import main, master_data
from onboarding.mail import SmtpSecurity, SmtpSettings
from onboarding.settings import SettingsError, load_settings


@pytest.fixture
def secret_file(tmp_path: Path) -> Path:
    path = tmp_path / "session_secret"
    path.write_text("not-to-be-shown\n")
    return path


@pytest.fixture
def environment(secret_file: Path) -> dict[str, str]:
    """The settings that have no default a test can use."""
    return {
        "PUBLIC_URL": "https://join.example.com/",
        "SESSION_SECRET_FILE": str(secret_file),
        "OIDC_ISSUER_URL": "https://auth.example.com/application/o/onboarding",
        "OIDC_CLIENT_SECRET_FILE": str(secret_file),
        "PRIVACY_POLICY_URL": "https://example.com/privacy",
        "SMTP_HOST": "smtp.example.com",
        "SMTP_USER": "onboarding@example.com",
        "SMTP_PASSWORD_FILE": str(secret_file),
        "MAIL_FROM": "onboarding@example.com",
        "AUTHENTIK_RECOVERY_URL": "https://auth.example.com/recovery/",
        "GRIST_URL": "http://grist-gate:8080/",
        "GRIST_API_KEY_FILE": str(secret_file),
    }


def test_reads_the_settings_and_their_defaults(environment: dict[str, str]) -> None:
    settings = load_settings(environment)

    assert settings.public_url == "https://join.example.com"
    assert settings.database_path == Path("/data/onboarding.sqlite3")
    assert settings.session_secret == "not-to-be-shown"
    assert settings.log_level == "INFO"
    assert settings.oidc_issuer_url == (
        "https://auth.example.com/application/o/onboarding/"
    )
    assert settings.oidc_client_id == "masterdata-onboarding"
    assert settings.allowed_groups == {"vorstand", "ag-technik"}
    assert settings.invite_default_days == 14
    assert settings.smtp == SmtpSettings(
        "smtp.example.com",
        465,
        SmtpSecurity.SSL,
        "onboarding@example.com",
        "not-to-be-shown",
    )
    assert settings.notify_email is None
    assert settings.association_name == "Cocolores"
    assert settings.recovery_url == "https://auth.example.com/recovery/"
    assert settings.grist_url == "http://grist-gate:8080"
    assert settings.grist_document == "stammdaten"
    assert settings.grist_api_key == "not-to-be-shown"
    assert settings.secure_cookies
    assert "not-to-be-shown" not in repr(settings)


def test_cookies_work_without_https_on_localhost_only(
    environment: dict[str, str],
) -> None:
    settings = load_settings(environment | {"PUBLIC_URL": "http://localhost:8000"})

    assert not settings.secure_cookies


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PUBLIC_URL", ""),
        ("PUBLIC_URL", "http://join.example.com"),
        ("SESSION_SECRET_FILE", "/does/not/exist"),
        ("LOG_LEVEL", "LOUD"),
        ("OIDC_ISSUER_URL", ""),
        ("OIDC_ISSUER_URL", "http://auth.example.com/"),
        ("OIDC_CLIENT_SECRET_FILE", "/does/not/exist"),
        ("ALLOWED_GROUPS", " , "),
        ("PRIVACY_POLICY_URL", ""),
        ("PRIVACY_POLICY_URL", "javascript:alert(1)"),
        ("SMTP_HOST", ""),
        ("SMTP_PORT", "smtp"),
        ("SMTP_SECURITY", "none"),
        ("SMTP_USER", ""),
        ("SMTP_PASSWORD_FILE", "/does/not/exist"),
        ("MAIL_FROM", ""),
        ("AUTHENTIK_RECOVERY_URL", ""),
        ("AUTHENTIK_RECOVERY_URL", "http://auth.example.com/recovery/"),
        ("GRIST_URL", ""),
        ("GRIST_URL", "grist:8080"),
        ("GRIST_API_KEY_FILE", "/does/not/exist"),
        ("INVITE_DEFAULT_DAYS", "0"),
        ("INVITE_DEFAULT_DAYS", "61"),
        ("INVITE_DEFAULT_DAYS", "two"),
    ],
)
def test_an_unusable_setting_is_named(
    environment: dict[str, str], name: str, value: str
) -> None:
    with pytest.raises(SettingsError, match=name):
        load_settings(environment | {name: value})


def test_a_mail_catcher_needs_no_login(environment: dict[str, str]) -> None:
    del environment["SMTP_USER"], environment["SMTP_PASSWORD_FILE"]
    catcher = {"SMTP_SECURITY": "plain", "SMTP_PORT": "1025"}

    settings = load_settings(environment | catcher)

    assert settings.smtp == SmtpSettings("smtp.example.com", 1025, SmtpSecurity.PLAIN)


def test_an_empty_secret_is_refused(
    environment: dict[str, str], tmp_path: Path
) -> None:
    empty = tmp_path / "empty"
    empty.write_text("\n")

    with pytest.raises(SettingsError, match="SESSION_SECRET_FILE"):
        load_settings(environment | {"SESSION_SECRET_FILE": str(empty)})


def test_the_service_does_not_start_without_a_required_setting(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["masterdata-onboarding", "serve"])

    assert main() == 2
    assert "PUBLIC_URL is not set" in capsys.readouterr().err


def test_master_data_is_the_grist_document(environment: dict[str, str]) -> None:
    assert isinstance(master_data(load_settings(environment)), GristMasterData)

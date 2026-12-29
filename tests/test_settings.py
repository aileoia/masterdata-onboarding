from pathlib import Path

import pytest

from onboarding.__main__ import main
from onboarding.settings import SettingsError, load_settings


@pytest.fixture
def secret_file(tmp_path: Path) -> Path:
    path = tmp_path / "session_secret"
    path.write_text("not-to-be-shown\n")
    return path


def test_reads_the_settings_and_their_defaults(secret_file: Path) -> None:
    settings = load_settings(
        {
            "PUBLIC_URL": "https://join.example.com/",
            "SESSION_SECRET_FILE": str(secret_file),
        }
    )

    assert settings.public_url == "https://join.example.com"
    assert settings.database_path == Path("/data/onboarding.sqlite3")
    assert settings.session_secret == "not-to-be-shown"
    assert settings.log_level == "INFO"
    assert settings.secure_cookies
    assert "not-to-be-shown" not in repr(settings)


def test_cookies_work_without_https_on_localhost_only(secret_file: Path) -> None:
    settings = load_settings(
        {
            "PUBLIC_URL": "http://localhost:8000",
            "SESSION_SECRET_FILE": str(secret_file),
        }
    )

    assert not settings.secure_cookies


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PUBLIC_URL", ""),
        ("PUBLIC_URL", "http://join.example.com"),
        ("SESSION_SECRET_FILE", "/does/not/exist"),
        ("LOG_LEVEL", "LOUD"),
    ],
)
def test_an_unusable_setting_is_named(secret_file: Path, name: str, value: str) -> None:
    environment = {
        "PUBLIC_URL": "https://join.example.com",
        "SESSION_SECRET_FILE": str(secret_file),
        name: value,
    }

    with pytest.raises(SettingsError, match=name):
        load_settings(environment)


def test_an_empty_secret_is_refused(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.write_text("\n")

    with pytest.raises(SettingsError, match="SESSION_SECRET_FILE"):
        load_settings(
            {
                "PUBLIC_URL": "https://join.example.com",
                "SESSION_SECRET_FILE": str(empty),
            }
        )


def test_the_service_does_not_start_without_a_required_setting(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["masterdata-onboarding", "serve"])

    assert main() == 2
    assert "PUBLIC_URL is not set" in capsys.readouterr().err

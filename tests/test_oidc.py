"""The Authlib client against a small Authentik made of canned answers."""

import time
from collections.abc import Iterator
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

from masterdata.memory import MemoryMasterData
from onboarding.app import create_app
from onboarding.database import upgrade_database
from onboarding.oidc import AuthentikProvider
from onboarding.settings import Settings
from tests.conftest import MemoryMailer, StoppedClock

ISSUER: str = "https://auth.example.com/application/o/onboarding/"


class CannedAuthentik:
    """Answers as Authentik does; the ID token is signed with a real key."""

    def __init__(self) -> None:
        self.key = RSAKey.generate_key(2048, {"kid": "test"})
        self.nonce = ""
        self.username: str | None = "vera.vorstand"
        self.reachable = True
        self.answers_json = True
        self.token_request: dict[str, list[str]] = {}

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if not self.reachable:
            raise httpx2.ConnectError("no answer", request=request)
        if not self.answers_json:
            return httpx2.Response(200, text="<h1>Starting</h1>")
        address = str(request.url)
        if address == f"{ISSUER}.well-known/openid-configuration":
            return httpx2.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": "https://auth.example.com/authorize/",
                    "token_endpoint": "https://auth.example.com/token/",
                    "jwks_uri": f"{ISSUER}jwks/",
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
            )
        if address == f"{ISSUER}jwks/":
            return httpx2.Response(
                200, json={"keys": [self.key.as_dict(private=False)]}
            )
        assert address == "https://auth.example.com/token/"
        self.token_request = parse_qs(request.content.decode())
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": "masterdata-onboarding",
            "sub": "1",
            "iat": now,
            "exp": now + 300,
            "nonce": self.nonce,
            "name": "Vera Vorstand",
            "email": "vera@example.com",
            "groups": ["vorstand", "eltern"],
        }
        if self.username is not None:
            claims["preferred_username"] = self.username
        id_token = jwt.encode({"alg": "RS256", "kid": "test"}, claims, self.key)
        return httpx2.Response(
            200,
            json={
                "access_token": "opaque",
                "token_type": "Bearer",
                "id_token": id_token,
            },
        )


@pytest.fixture
def authentik() -> CannedAuthentik:
    return CannedAuthentik()


@pytest.fixture
def oidc_client(
    settings: Settings, clock: StoppedClock, authentik: CannedAuthentik
) -> Iterator[TestClient]:
    provider = AuthentikProvider(
        settings.oidc_issuer_url,
        settings.oidc_client_id,
        settings.oidc_client_secret,
        settings.public_url,
    )
    provider.client.client_kwargs["transport"] = httpx2.MockTransport(authentik)
    upgrade_database(settings.database_path)
    application: FastAPI = create_app(
        settings, provider, MemoryMailer(), MemoryMasterData, clock
    )
    with TestClient(
        application, base_url="https://join.example.com", follow_redirects=False
    ) as opened:
        yield opened


def start(client: TestClient, authentik: CannedAuthentik) -> dict[str, str]:
    """Begin a login; the parameters the browser takes to Authentik."""
    answer = client.get("/admin/login")
    assert answer.status_code == 302
    query = parse_qs(urlsplit(answer.headers["Location"]).query)
    authentik.nonce = query["nonce"][0]
    return {name: values[0] for name, values in query.items()}


def test_a_whole_login(oidc_client: TestClient, authentik: CannedAuthentik) -> None:
    sent = start(oidc_client, authentik)

    assert sent["redirect_uri"] == "https://join.example.com/admin/callback"
    assert sent["scope"] == "openid profile email"
    assert sent["code_challenge_method"] == "S256"
    answer = oidc_client.get(f"/admin/callback?code=one&state={sent['state']}")
    assert (answer.status_code, answer.headers["Location"]) == (303, "/admin/")
    assert authentik.token_request["code_verifier"]
    assert "Vera Vorstand" in oidc_client.get("/admin/").text


def test_a_callback_with_a_strange_state_fails(
    oidc_client: TestClient, authentik: CannedAuthentik
) -> None:
    start(oidc_client, authentik)

    assert oidc_client.get("/admin/callback?code=one&state=other").status_code == 401


def test_a_refusal_by_authentik_is_a_failed_login(
    oidc_client: TestClient, authentik: CannedAuthentik
) -> None:
    sent = start(oidc_client, authentik)

    answer = oidc_client.get(
        f"/admin/callback?error=access_denied&state={sent['state']}"
    )

    assert answer.status_code == 401


def test_a_token_for_another_login_fails(
    oidc_client: TestClient, authentik: CannedAuthentik
) -> None:
    sent = start(oidc_client, authentik)
    authentik.nonce = "of another login"

    answer = oidc_client.get(f"/admin/callback?code=one&state={sent['state']}")

    assert answer.status_code == 401


def test_a_token_without_a_username_fails(
    oidc_client: TestClient, authentik: CannedAuthentik
) -> None:
    sent = start(oidc_client, authentik)
    authentik.username = None

    answer = oidc_client.get(f"/admin/callback?code=one&state={sent['state']}")

    assert answer.status_code == 401


def test_an_unreachable_authentik_is_a_failed_login(
    oidc_client: TestClient, authentik: CannedAuthentik
) -> None:
    authentik.reachable = False

    assert oidc_client.get("/admin/login").status_code == 401


def test_an_answer_that_is_no_json_is_a_failed_login(
    oidc_client: TestClient, authentik: CannedAuthentik
) -> None:
    sent = start(oidc_client, authentik)
    authentik.answers_json = False

    answer = oidc_client.get(f"/admin/callback?code=one&state={sent['state']}")

    assert answer.status_code == 401


def test_authentik_starting_up_is_a_failed_login(
    oidc_client: TestClient, authentik: CannedAuthentik
) -> None:
    authentik.answers_json = False

    assert oidc_client.get("/admin/login").status_code == 401

"""The login at Authentik with OpenID Connect; nothing else imports Authlib."""

import httpx2
from authlib.integrations.base_client import OAuthError
from authlib.integrations.starlette_client import OAuth, StarletteOAuth2App
from fastapi import Request, Response
from joserfc.errors import JoseError
from pydantic import BaseModel

from onboarding.identity import CALLBACK_PATH, Identity, LoginFailed

SECONDS: float = 10.0


class Claims(BaseModel):
    """What we use of Authentik's ID token."""

    preferred_username: str
    name: str = ""
    email: str = ""
    groups: frozenset[str] = frozenset()


class AuthentikProvider:
    def __init__(
        self, issuer_url: str, client_id: str, client_secret: str, public_url: str
    ) -> None:
        self.issuer_url = issuer_url
        # From the setting, because behind Traefik the request says http.
        self.redirect_uri = public_url + CALLBACK_PATH
        self.client: StarletteOAuth2App = OAuth().register(
            name="authentik",
            client_id=client_id,
            client_secret=client_secret,
            server_metadata_url=f"{issuer_url}.well-known/openid-configuration",
            client_kwargs={
                "scope": "openid profile email",
                "code_challenge_method": "S256",
                "timeout": SECONDS,
            },
        )

    async def start_login(self, request: Request) -> Response:
        try:
            return await self.client.authorize_redirect(request, self.redirect_uri)
        # No answer, or one that is no JSON.
        except (ValueError, httpx2.HTTPError) as error:
            raise LoginFailed(type(error).__name__) from error

    async def finish_login(self, request: Request) -> Identity:
        try:
            token = await self.client.authorize_access_token(request)
            claims = Claims.model_validate(token.get("userinfo"))
        # A state that is unknown or too old, a refusal by Authentik, a broken
        # token, claims without a username, no answer, or one that is no JSON.
        except (OAuthError, JoseError, ValueError, httpx2.HTTPError) as error:
            raise LoginFailed(type(error).__name__) from error
        return Identity(
            claims.preferred_username, claims.name, claims.email, claims.groups
        )

    def logout_url(self) -> str:
        return f"{self.issuer_url}end-session/"

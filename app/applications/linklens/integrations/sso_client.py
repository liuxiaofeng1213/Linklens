"""MI-SSO OAuth HTTP calls. Credentials and upstream responses stay server-side."""
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, Field

from app.applications.linklens.infra.config import Settings


class SSOProfile(BaseModel):
    employeeNo: str = Field(min_length=1, max_length=64)
    first_name: str = Field(min_length=1, max_length=100)
    email: str | None = None


class SSOClient:
    def __init__(self, config: Settings):
        self.config = config

    def authorize_url(self, state: str) -> str:
        return f"{self.config.sso_base_url.rstrip('/')}/cas/oauth2.0/authorize?" + urlencode({
            "client_id": self.config.sso_client_id,
            "redirect_uri": self.config.sso_redirect_uri,
            "response_type": "code",
            "access_type": "online",
            "scope": "user:email read:org",
            "state": state,
        })

    async def profile(self, code: str) -> tuple[str, SSOProfile]:
        async with httpx.AsyncClient(
            base_url=self.config.sso_base_url.rstrip('/'), timeout=15,
        ) as client:
            response = await client.post("/cas/oauth2.0/accessToken", data={
                "grant_type": "authorization_code",
                "client_id": self.config.sso_client_id,
                "client_secret": self.config.sso_client_secret.get_secret_value(),
                "redirect_uri": self.config.sso_redirect_uri,
                "code": code,
            })
            response.raise_for_status()
            token = response.json()["access_token"]
            if not isinstance(token, str) or not token:
                raise ValueError("Missing SSO access token")
            response = await client.post("/cas/oauth2.0/profile", data={"access_token": token})
            response.raise_for_status()
            payload = response.json()
            subject = payload[self.config.sso_subject_field]
            if not isinstance(subject, str) or not subject.strip() or len(subject) > 255:
                raise ValueError("Missing SSO subject")
            return subject, SSOProfile.model_validate(payload)

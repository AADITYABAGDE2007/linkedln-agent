from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.config import get_settings
from app.database import SessionLocal
from app.models import LinkedInCredential, OAuthState
from app.security import decrypt_token, encrypt_token, hash_state

AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
API_BASE = "https://api.linkedin.com/rest"


def _as_utc(value: datetime) -> datetime:
    # SQLite drops timezone metadata from DateTime(timezone=True) columns.
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def authorization_url(state: str) -> str:
    settings = get_settings()
    if not settings.linkedin_client_id or not settings.linkedin_redirect_uri:
        raise HTTPException(status_code=503, detail="Set LinkedIn client credentials and exact redirect URI first")
    with SessionLocal() as db:
        db.execute(delete(OAuthState).where(OAuthState.expires_at < datetime.now(timezone.utc)))
        db.add(OAuthState(state_hash=hash_state(state), expires_at=datetime.now(timezone.utc) + timedelta(minutes=10)))
        db.commit()
    return AUTH_URL + "?" + urlencode({
        "response_type": "code", "client_id": settings.linkedin_client_id,
        "redirect_uri": settings.linkedin_redirect_uri, "state": state,
        "scope": " ".join(settings.scope_list),
    })


async def exchange_code(code: str, state: str) -> tuple[str, str, str, datetime]:
    settings = get_settings()
    with SessionLocal() as db:
        record = db.get(OAuthState, hash_state(state))
        if not record or _as_utc(record.expires_at) < datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="OAuth state is invalid or expired")
        db.delete(record)
        db.commit()
    if not all((settings.linkedin_client_id, settings.linkedin_client_secret, settings.linkedin_redirect_uri)):
        raise HTTPException(status_code=503, detail="LinkedIn OAuth is not configured")
    async with httpx.AsyncClient(timeout=25) as client:
        token_response = await client.post(TOKEN_URL, data={
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": settings.linkedin_redirect_uri,
            "client_id": settings.linkedin_client_id,
            "client_secret": settings.linkedin_client_secret,
        }, headers={"Content-Type": "application/x-www-form-urlencoded"})
        if token_response.is_error:
            raise HTTPException(status_code=502, detail=f"LinkedIn token exchange failed ({token_response.status_code})")
        token_data = token_response.json()
        access_token = token_data["access_token"]
        user_response = await client.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
        if user_response.is_error:
            raise HTTPException(status_code=502, detail="LinkedIn profile lookup failed")
    user = user_response.json()
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(token_data.get("expires_in", 5184000)))
    with SessionLocal() as db:
        credential = db.get(LinkedInCredential, 1)
        values = dict(member_sub=user["sub"], member_name=user.get("name", ""),
                      encrypted_access_token=encrypt_token(access_token), expires_at=expires_at)
        if credential:
            for key, value in values.items():
                setattr(credential, key, value)
        else:
            db.add(LinkedInCredential(id=1, **values))
        db.commit()
    return user.get("name", "LinkedIn member"), user["sub"], access_token, expires_at


def get_credential() -> tuple[LinkedInCredential, str]:
    with SessionLocal() as db:
        item = db.get(LinkedInCredential, 1)
        if not item:
            raise HTTPException(status_code=409, detail="Connect LinkedIn first at /auth/linkedin")
        if _as_utc(item.expires_at) < datetime.now(timezone.utc):
            raise HTTPException(status_code=401, detail="LinkedIn access token expired; reconnect the account")
        detached = LinkedInCredential(id=item.id, member_sub=item.member_sub, member_name=item.member_name,
                                      encrypted_access_token=item.encrypted_access_token, expires_at=item.expires_at)
    return detached, decrypt_token(detached.encrypted_access_token)


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Linkedin-Version": get_settings().linkedin_api_version,
            "X-Restli-Protocol-Version": "2.0.0", "Content-Type": "application/json"}


async def publish_text_post(commentary: str) -> str:
    credential, token = get_credential()
    payload = {"author": f"urn:li:person:{credential.member_sub}", "commentary": commentary,
               "visibility": "PUBLIC", "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
               "lifecycleState": "PUBLISHED", "isReshareDisabledByAuthor": False}
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(f"{API_BASE}/posts", json=payload, headers=_headers(token))
    if response.is_error:
        detail = "LinkedIn post request failed. Confirm w_member_social access and the configured API version."
        if response.status_code in (401, 403):
            detail = "LinkedIn rejected the post permission. Check OAuth scopes and app product access."
        raise HTTPException(status_code=502, detail=detail)
    return response.headers.get("x-restli-id", "")


async def fetch_analytics() -> dict:
    _, token = get_credential()
    metrics = ["IMPRESSION", "MEMBERS_REACHED", "RESHARE", "REACTION", "COMMENT"]
    result: dict[str, int | str] = {}
    async with httpx.AsyncClient(timeout=30) as client:
        for metric in metrics:
            response = await client.get(f"{API_BASE}/memberCreatorPostAnalytics",
                                        params={"q": "me", "queryType": metric, "aggregation": "TOTAL"},
                                        headers=_headers(token))
            if response.status_code == 403:
                raise HTTPException(status_code=403, detail="LinkedIn has not granted r_member_postAnalytics for this app/member")
            if response.is_error:
                raise HTTPException(status_code=502, detail=f"LinkedIn analytics request failed ({response.status_code})")
            body = response.json()
            elements = body.get("elements", [])
            result[metric.lower()] = sum(int(item.get("count", 0)) for item in elements)
    return result

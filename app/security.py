import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Header, HTTPException

from app.config import get_settings


def require_app_token(x_app_token: str | None = Header(default=None)) -> None:
    expected = get_settings().app_access_token
    if not expected:
        raise HTTPException(status_code=503, detail="APP_ACCESS_TOKEN is not configured")
    if not x_app_token or not hmac.compare_digest(x_app_token, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing X-App-Token")


def encrypt_token(value: str) -> str:
    key = get_settings().token_encryption_key
    if not key:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY must be configured before connecting LinkedIn")
    return Fernet(key.encode()).encrypt(value.encode()).decode()


def decrypt_token(value: str) -> str:
    key = get_settings().token_encryption_key
    if not key:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode()).decrypt(value.encode()).decode()
    except (InvalidToken, ValueError) as exc:
        raise RuntimeError("Could not decrypt the stored LinkedIn token; check TOKEN_ENCRYPTION_KEY") from exc


def hash_state(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()

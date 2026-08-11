"""Auth utilities: JWT creation/verification and password hashing."""
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import jwt
from jwt import InvalidTokenError
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.database import get_db
from app import models

_configured_secret = (os.getenv("APP_SECRET_KEY") or "").strip()
_is_production = bool(os.getenv("K_SERVICE")) or os.getenv("APP_ENV", "").lower() == "production"
if not _configured_secret:
    if _is_production:
        raise RuntimeError("APP_SECRET_KEY must be configured in production")
    _configured_secret = secrets.token_urlsafe(48)
    logging.getLogger(__name__).warning(
        "APP_SECRET_KEY is not configured; using a temporary local-development key"
    )
elif len(_configured_secret) < 32:
    if _is_production:
        raise RuntimeError("APP_SECRET_KEY must contain at least 32 characters in production")
    logging.getLogger(__name__).warning(
        "APP_SECRET_KEY is shorter than the recommended 32 characters"
    )

SECRET_KEY = _configured_secret
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24 * 7  # 7 days
_DUMMY_PASSWORD_HASH = "$2b$12$mHVf2oRj/nQ6z4p14shjG.y9KKOEvtPzeIluknrWeJapB0l5ZENVy"

bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be 72 UTF-8 bytes or fewer")
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    if len(plain.encode("utf-8")) > 72:
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def verify_password_constant_cost(plain: str, hashed: Optional[str]) -> bool:
    """Run bcrypt even for an unknown user, without accepting the dummy hash."""
    candidate = hashed if hashed else _DUMMY_PASSWORD_HASH
    verified = verify_password(plain, candidate)
    return bool(hashed) and verified


def create_access_token(user_id: int, email: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    return jwt.encode({"sub": str(user_id), "email": email, "exp": expire}, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload.get("sub", ""))
        if user_id <= 0:
            return None
        payload["user_id"] = user_id
        return payload
    except (InvalidTokenError, TypeError, ValueError):
        return None


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> models.User:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    payload = decode_token(credentials.credentials)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    user = db.query(models.User).filter(models.User.id == payload["user_id"]).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user

import hmac
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import Settings, get_settings

bearer = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail, {"WWW-Authenticate": "Bearer"})


def login(username: str, password: str, settings: Settings) -> str:
    user_ok = hmac.compare_digest(username.encode(), settings.driver_username.encode())
    password_ok = hmac.compare_digest(password.encode(), settings.driver_password.encode())
    if not (user_ok and password_ok):
        raise _unauthorized("Wrong username or password")
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.token_minutes)
    return jwt.encode({"sub": username, "exp": expires}, settings.jwt_secret, algorithm="HS256")


def current_driver(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    settings: Settings = Depends(get_settings),
) -> str:
    if credentials is None:
        raise _unauthorized("Missing token")
    try:
        claims = jwt.decode(credentials.credentials, settings.jwt_secret,
                            algorithms=["HS256"], options={"require": ["sub", "exp"]})
    except jwt.InvalidTokenError:
        raise _unauthorized("Invalid or expired token")
    return claims["sub"]

from __future__ import annotations

import hmac
from collections.abc import Iterator

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import Settings
from .models import Atm
from .services import verify_api_key

_bearer = HTTPBearer(auto_error=False)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.sessionmaker() as session:
        yield session


def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    settings: Settings = Depends(get_settings),
) -> None:
    """Operator access. To be replaced by OIDC/SSO with roles before a pilot."""
    if credentials is None or not hmac.compare_digest(
        credentials.credentials.encode(), settings.admin_token.encode()
    ):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid or missing admin token", headers={"WWW-Authenticate": "Bearer"}
        )


def authenticate_atm(
    atm_id: str,
    x_atm_key: str | None = Header(default=None),
    session: Session = Depends(get_session),
) -> Atm:
    """Device access: the ATM's own API key, sent in the X-ATM-Key header.
    Unknown ATMs and wrong keys get the same response, so IDs can't be probed."""
    atm = session.get(Atm, atm_id)
    if atm is None or not x_atm_key or not verify_api_key(x_atm_key, atm.api_key_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid ATM credentials")
    return atm

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .auth import has_role, resolve_session
from .config import Settings
from .db import utcnow
from .models import Atm, User
from .services import verify_api_key

_bearer = HTTPBearer(auto_error=False)

SESSION_COOKIE = "atm_session"
# Browsers can't add custom headers to cross-site requests without a CORS
# preflight we don't allow, so requiring one on cookie-authenticated writes
# blocks cross-site request forgery (on top of SameSite=Strict cookies).
CSRF_HEADER = "X-Requested-With"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.sessionmaker() as session:
        yield session


def client_ip(request: Request) -> str:
    # Behind a reverse proxy, run uvicorn with --proxy-headers so this is the real client.
    return request.client.host if request.client else ""


@dataclass
class Principal:
    user: User
    token: str
    via_cookie: bool


def _unauthorized(detail: str = "Sign in required") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"})


def current_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Principal:
    """The signed-in user, from a bearer token (API clients) or the session
    cookie (the dashboard)."""
    via_cookie = False
    token = credentials.credentials if credentials else None
    if not token:
        token = request.cookies.get(SESSION_COOKIE)
        via_cookie = token is not None
    if not token:
        raise _unauthorized()
    if via_cookie and request.method not in SAFE_METHODS and not request.headers.get(CSRF_HEADER):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing {CSRF_HEADER} header")
    row = resolve_session(session, settings, token, utcnow())
    if row is None:
        raise _unauthorized("Your session has expired. Please sign in again.")
    return Principal(row.user, token, via_cookie)


def require_role(role: str) -> Callable[..., User]:
    def dependency(principal: Principal = Depends(current_principal)) -> User:
        if not has_role(principal.user, role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"This needs the {role} role")
        return principal.user

    return dependency


require_viewer = require_role("viewer")
require_operator = require_role("operator")
require_admin = require_role("admin")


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

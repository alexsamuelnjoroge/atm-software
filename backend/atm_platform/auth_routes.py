"""Sign-in, user management and the audit log."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import (
    LoginFailed,
    active_admin_count,
    audit,
    authenticate,
    create_session,
    create_user,
    hash_password,
    normalize_email,
    password_problem,
    revoke_session,
    revoke_user_sessions,
    verify_password,
)
from .config import Settings
from .db import utcnow
from .deps import (
    SESSION_COOKIE,
    Principal,
    client_ip,
    current_principal,
    get_session,
    get_settings,
    require_admin,
)
from .models import AuditEvent, User
from .schemas import (
    AuditEventRead,
    LoginRequest,
    LoginResult,
    PasswordChange,
    UserCreate,
    UserRead,
    UserUpdate,
)

router = APIRouter(prefix="/api/v1")


def _set_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_max_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/api",
    )


# ---------- Sessions ----------

@router.post("/auth/login", response_model=LoginResult, tags=["auth"])
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    now = utcnow()
    ip = client_ip(request)
    try:
        user = authenticate(session, settings, body.email, body.password, now)
    except LoginFailed as e:
        audit(session, "auth.login_failed", actor_email=normalize_email(body.email)[:254], ip=ip, now=now)
        session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e)) from None

    audit(session, "auth.login", actor=user, ip=ip, now=now)
    token, row = create_session(session, settings, user, now, ip, request.headers.get("user-agent", ""))
    _set_cookie(response, settings, token)
    return LoginResult(token=token, expires_at=row.expires_at, user=UserRead.model_validate(user))


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
def logout(
    request: Request,
    response: Response,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
):
    audit(session, "auth.logout", actor=principal.user, ip=client_ip(request))
    revoke_session(session, principal.token)  # commits
    response.delete_cookie(SESSION_COOKIE, path="/api")


@router.get("/auth/me", response_model=UserRead, tags=["auth"])
def me(principal: Principal = Depends(current_principal)):
    return principal.user


@router.post("/auth/password", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
def change_password(
    body: PasswordChange,
    request: Request,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
):
    """Changes your own password and signs out your other sessions."""
    user = principal.user
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Your current password is incorrect.")
    problem = password_problem(body.new_password)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    user.password_hash = hash_password(body.new_password)
    revoke_user_sessions(session, user.id, keep_token=principal.token)
    audit(session, "auth.password_changed", actor=user, target=user.email, ip=client_ip(request))
    session.commit()


# ---------- Users (admins) ----------

@router.get("/users", response_model=list[UserRead], tags=["users"], dependencies=[Depends(require_admin)])
def list_users(session: Session = Depends(get_session)):
    return session.scalars(select(User).order_by(User.disabled, User.name)).all()


@router.post("/users", response_model=UserRead, status_code=status.HTTP_201_CREATED, tags=["users"])
def add_user(
    body: UserCreate,
    request: Request,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    if session.scalar(select(User.id).where(User.email == normalize_email(body.email))) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email already exists")
    try:
        user = create_user(
            session, email=body.email, name=body.name, role=body.role, password=body.password, phone=body.phone
        )
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    audit(
        session, "user.created", actor=admin, target=user.email, detail={"role": user.role}, ip=client_ip(request)
    )
    try:
        session.commit()
    except IntegrityError:  # created concurrently
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email already exists") from None
    return user


@router.patch("/users/{user_id}", response_model=UserRead, tags=["users"])
def update_user(
    user_id: int,
    body: UserUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    sent = body.model_fields_set
    changes: dict = {}

    removes_admin = user.role == "admin" and not user.disabled and (
        ("role" in sent and body.role != "admin") or ("disabled" in sent and body.disabled)
    )
    if removes_admin and active_admin_count(session) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "This is the last active admin. Make someone else an admin first.")

    if "name" in sent and body.name is not None and body.name != user.name:
        user.name = body.name.strip()
        changes["name"] = user.name
    if "role" in sent and body.role is not None and body.role != user.role:
        changes["role"] = {"from": user.role, "to": body.role}
        user.role = body.role
    if "phone" in sent and body.phone != user.phone:
        user.phone = body.phone
        changes["phone"] = "updated" if body.phone else "removed"
    if "disabled" in sent and body.disabled is not None and body.disabled != user.disabled:
        user.disabled = body.disabled
        changes["disabled"] = body.disabled
        if body.disabled:
            revoke_user_sessions(session, user.id)
    if "password" in sent and body.password is not None:
        problem = password_problem(body.password)
        if problem:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
        user.password_hash = hash_password(body.password)
        revoke_user_sessions(session, user.id)
        changes["password"] = "reset"
    if body.unlock and (user.locked_until is not None or user.failed_logins):
        user.locked_until = None
        user.failed_logins = 0
        changes["unlocked"] = True

    if changes:
        audit(session, "user.updated", actor=admin, target=user.email, detail=changes, ip=client_ip(request))
    session.commit()
    return user


# ---------- Audit log (admins) ----------

@router.get("/audit", response_model=list[AuditEventRead], tags=["audit"], dependencies=[Depends(require_admin)])
def list_audit_events(
    action: str | None = Query(None, max_length=64, description="Only actions starting with this, e.g. 'auth.'"),
    limit: int = Query(100, ge=1, le=500),
    session: Session = Depends(get_session),
):
    query = select(AuditEvent).order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).limit(limit)
    if action:
        query = query.where(AuditEvent.action.startswith(action, autoescape=True))
    return session.scalars(query).all()

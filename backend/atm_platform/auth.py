"""Operator accounts: passwords, sessions, roles and the audit log.

Passwords are hashed with scrypt (Python standard library). Sessions are
random tokens; only their SHA-256 hash is stored, so a database leak doesn't
leak usable sessions. Sessions end after an idle timeout or a maximum age,
and are revoked when a user is disabled or changes their password.

Single sign-on (OIDC) can be added later as another way to create a
session; roles, sessions and the audit log stay the same.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import Settings
from .models import AuditEvent, User, UserSession

ROLES = ("viewer", "operator", "admin")
ROLE_RANK = {role: i for i, role in enumerate(ROLES)}
MIN_PASSWORD_LENGTH = 12

# scrypt cost: N=2^15, r=8, p=3 (an OWASP-recommended setting, ~32 MiB per hash).
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**15, 8, 3
_SCRYPT_MAXMEM = 64 * 1024 * 1024


def has_role(user: User, role: str) -> bool:
    return ROLE_RANK.get(user.role, -1) >= ROLE_RANK[role]


def normalize_email(email: str) -> str:
    return email.strip().lower()


# ---------- Passwords ----------

def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, maxmem=_SCRYPT_MAXMEM, dklen=32
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=_SCRYPT_MAXMEM,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Verified against when the email is unknown, so a failed sign-in takes the
# same time whether or not the account exists.
_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    return _DUMMY_HASH


def password_problem(password: str) -> str | None:
    """Why a new password is unacceptable, or None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > 256:
        return "Use at most 256 characters."
    return None


# ---------- Sign-in ----------

class LoginFailed(Exception):
    """Sign-in refused. The message is safe to show: it never says whether
    the email exists."""


def authenticate(session: Session, settings: Settings, email: str, password: str, now: datetime) -> User:
    user = session.scalar(select(User).where(User.email == normalize_email(email)))
    if user is None:
        verify_password(password, _dummy_hash())
        raise LoginFailed("Incorrect email or password.")
    if user.locked_until is not None and user.locked_until > now:
        raise LoginFailed("Too many failed attempts. Try again later or ask an admin to unlock the account.")

    if not verify_password(password, user.password_hash) or user.disabled:
        if not user.disabled:
            user.failed_logins += 1
            if user.failed_logins >= settings.login_max_failures:
                user.locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
                user.failed_logins = 0
        session.commit()
        raise LoginFailed("Incorrect email or password.")

    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    return user


# ---------- Sessions ----------

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(
    session: Session, settings: Settings, user: User, now: datetime, ip: str = "", user_agent: str = ""
) -> tuple[str, UserSession]:
    token = "ses_" + secrets.token_urlsafe(32)
    row = UserSession(
        token_hash=hash_token(token),
        user_id=user.id,
        created_at=now,
        expires_at=now + timedelta(hours=settings.session_max_hours),
        last_used_at=now,
        ip=ip[:64],
        user_agent=user_agent[:255],
    )
    session.add(row)
    session.commit()
    return token, row


def resolve_session(session: Session, settings: Settings, token: str, now: datetime) -> UserSession | None:
    """The live session for a token, or None. Extends the idle timeout."""
    row = session.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
    if row is None:
        return None
    idle_limit = row.last_used_at + timedelta(minutes=settings.session_idle_minutes)
    if now >= row.expires_at or now >= idle_limit or row.user.disabled:
        session.delete(row)
        session.commit()
        return None
    # Write at most once a minute, not on every request.
    if now - row.last_used_at >= timedelta(minutes=1):
        row.last_used_at = now
        session.commit()
    return row


def revoke_session(session: Session, token: str) -> None:
    session.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))
    session.commit()


def revoke_user_sessions(session: Session, user_id: int, keep_token: str | None = None) -> None:
    stmt = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_token is not None:
        stmt = stmt.where(UserSession.token_hash != hash_token(keep_token))
    session.execute(stmt)


def purge_expired_sessions(session: Session, settings: Settings, now: datetime) -> int:
    idle_cutoff = now - timedelta(minutes=settings.session_idle_minutes)
    result = session.execute(
        delete(UserSession).where((UserSession.expires_at <= now) | (UserSession.last_used_at <= idle_cutoff))
    )
    session.commit()
    return result.rowcount or 0


# ---------- Users ----------

def create_user(
    session: Session, *, email: str, name: str, role: str, password: str, phone: str | None = None
) -> User:
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    user = User(
        email=normalize_email(email), name=name.strip(), role=role, phone=phone, password_hash=hash_password(password)
    )
    session.add(user)
    session.flush()
    return user


def active_admin_count(session: Session) -> int:
    return len(session.scalars(select(User.id).where(User.role == "admin", User.disabled.is_(False))).all())


# ---------- Audit ----------

def audit(
    session: Session,
    action: str,
    *,
    actor: User | None = None,
    actor_email: str = "",
    target: str = "",
    detail: dict | None = None,
    ip: str = "",
    now: datetime | None = None,
) -> None:
    """Adds an audit record to the session; the caller commits."""
    event = AuditEvent(
        actor_id=actor.id if actor else None,
        actor_email=actor.email if actor else actor_email,
        action=action,
        target=target,
        detail=detail or {},
        ip=ip[:64],
    )
    if now is not None:
        event.at = now
    session.add(event)

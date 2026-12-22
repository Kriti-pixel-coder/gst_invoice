"""Passwords, sign-in, roles, and server-side lockout. No Streamlit in here.

Passwords are stored as salted Argon2id hashes (via argon2-cffi).
A stored value of "!" (the passwordless demo user) is not a hash and can never match.
"""

import base64
import hashlib
import hmac
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.logging_config import log_event
from app.storage.tables import AuditLog, User

log = logging.getLogger(__name__)

ROLES = ("staff", "admin")
MIN_PASSWORD_LENGTH = 10
MAX_FAILURES = 5
LOCK_SECONDS = 60

_HASHER = PasswordHasher()


class AuthError(ValueError):
    """A sign-up or password change that was refused. The message is safe to show."""


@dataclass(frozen=True)
class Account:
    user_id: int
    email: str
    role: str


@dataclass(frozen=True)
class LoginResult:
    account: Account | None
    locked_seconds: int = 0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def is_real_password_hash(stored: str | None) -> bool:
    s = stored or ""
    return s.startswith("$argon2") or s.startswith("scrypt$")


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def _verify_legacy_scrypt(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=32,
        )
        return hmac.compare_digest(digest, base64.b64decode(expected))
    except (ValueError, TypeError):
        return False


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    if stored.startswith("$argon2"):
        try:
            return _HASHER.verify(stored, password)
        except VerificationError:
            return False
    if stored.startswith("scrypt$"):
        return _verify_legacy_scrypt(password, stored)
    return False


_DUMMY_HASH = hash_password("not-a-real-password-constant-time")


def normalise_email(email: str) -> str:
    return (email or "").strip().lower()


def check_new_password(email: str, password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"Use at least {MIN_PASSWORD_LENGTH} characters for the password.")
    if password.lower() == normalise_email(email):
        raise AuthError("The password cannot be the same as the email address.")


def _find(session: Session, email: str) -> User | None:
    return session.scalar(select(User).where(func.lower(User.email) == normalise_email(email)))


def has_real_accounts(session: Session) -> bool:
    """False on a fresh database, or one that holds only passwordless demo users."""
    stmt = select(User.user_id).where(
        User.is_active.is_(True),
        or_(User.password_hash.like("$argon2%"), User.password_hash.like("scrypt$%")),
    ).limit(1)
    return session.scalar(stmt) is not None


def create_user(session: Session, email: str, password: str, role: str = "staff") -> Account:
    email = normalise_email(email)
    if "@" not in email or "." not in email.rsplit("@", 1)[-1]:
        raise AuthError("Enter a valid email address.")
    if role not in ROLES:
        raise AuthError(f"Role must be one of: {', '.join(ROLES)}.")
    check_new_password(email, password)
    user = _find(session, email)
    if user is not None and is_real_password_hash(user.password_hash):
        raise AuthError("There is already an account with this email address.")
    if user is None:  # a demo user with no password can be claimed
        user = User(email=email, role=role, password_hash="!", is_active=True)
        session.add(user)
    user.role = role
    user.password_hash = hash_password(password)
    user.is_active = True
    user.failed_attempts = 0
    user.locked_until = None
    session.flush()
    log_event(log, "auth.user_created", user_id=user.user_id, role=role)
    return Account(user.user_id, user.email, user.role)


def _record_auth_audit(session: Session, *, user_id: int | None, action: str, detail: str | None = None) -> None:
    session.add(AuditLog(user_id=user_id, client_id=None, action=action, new_value=detail))


def login(session: Session, email: str, password: str) -> LoginResult:
    """Attempt sign-in with server-side lockout and audit logging.

    Never raises on wrong credentials or lockout so callers' session_scope commits the
    updated attempt counter, lock timestamp, and audit row.
    """
    now = _utcnow()
    user = _find(session, email)
    if user is not None and user.locked_until is not None:
        if user.locked_until > now:
            remaining = max(1, int((user.locked_until - now).total_seconds()))
            verify_password(password, _DUMMY_HASH)
            log_event(log, "auth.login_blocked_locked", level=logging.WARNING, user_id=user.user_id)
            return LoginResult(account=None, locked_seconds=remaining)
        user.locked_until = None
        user.failed_attempts = 0

    stored_hash = user.password_hash if (user is not None and user.is_active) else _DUMMY_HASH
    ok = verify_password(password, stored_hash)

    if user is not None and user.is_active and ok:
        if user.password_hash.startswith("scrypt$"):
            user.password_hash = hash_password(password)
        user.failed_attempts = 0
        user.locked_until = None
        _record_auth_audit(session, user_id=user.user_id, action="login", detail=user.email)
        session.flush()
        log_event(log, "auth.login_success", user_id=user.user_id, role=user.role)
        return LoginResult(account=Account(user.user_id, user.email, user.role))

    locked_seconds = 0
    if user is not None and user.is_active:
        user.failed_attempts = (user.failed_attempts or 0) + 1
        if user.failed_attempts >= MAX_FAILURES:
            user.locked_until = now + timedelta(seconds=LOCK_SECONDS)
            user.failed_attempts = 0
            locked_seconds = LOCK_SECONDS
            _record_auth_audit(session, user_id=user.user_id, action="lockout", detail=f"locked {LOCK_SECONDS}s")
            log_event(log, "auth.account_locked", level=logging.WARNING, user_id=user.user_id)
        else:
            _record_auth_audit(session, user_id=user.user_id, action="login_failed", detail="invalid credentials")
            log_event(log, "auth.login_failed", level=logging.WARNING, user_id=user.user_id)
    else:
        log_event(log, "auth.login_failed", level=logging.WARNING)
    session.flush()
    return LoginResult(account=None, locked_seconds=locked_seconds)


def authenticate(session: Session, email: str, password: str) -> Account | None:
    """The account if the email and password match and account is active/unlocked, else None."""
    return login(session, email, password).account


def record_logout(session: Session, user_id: int) -> None:
    """Record a user sign-out in the audit log."""
    user = session.get(User, user_id)
    detail = user.email if user else None
    _record_auth_audit(session, user_id=user_id if user else None, action="logout", detail=detail)
    session.flush()
    log_event(log, "auth.logout", user_id=user_id)


def change_password(session: Session, user_id: int, current: str, new: str) -> None:
    user = session.get(User, user_id)
    if user is None or not user.is_active or not verify_password(current, user.password_hash):
        raise AuthError("The current password is not right.")
    check_new_password(user.email, new)
    user.password_hash = hash_password(new)
    _record_auth_audit(session, user_id=user.user_id, action="change_password", detail=user.email)
    session.flush()
    log_event(log, "auth.password_changed", user_id=user.user_id)


def load_account(session: Session, user_id: int) -> Account | None:
    """Used on every page run, so a user removed or deactivated mid-session is signed out."""
    user = session.get(User, user_id)
    if user is None or not user.is_active or not is_real_password_hash(user.password_hash):
        return None
    return Account(user.user_id, user.email, user.role)

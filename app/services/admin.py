"""Admin-only user, client, assignment, and audit-log operations."""

import logging

from sqlalchemy.orm import Session

from app.domain.gstin import explain_problem
from app.logging_config import log_event
from app.services import auth
from app.storage import repositories as repo

log = logging.getLogger(__name__)


class AdminError(ValueError):
    """An admin operation was refused. The message is safe to display."""


def list_users(session: Session, *, admin_user_id: int) -> list[dict]:
    repo.require_admin(session, admin_user_id)
    return [
        {
            "user_id": u.user_id,
            "email": u.email,
            "role": u.role,
            "is_active": u.is_active,
            "locked": bool(u.locked_until and u.locked_until > repo.utcnow()),
        }
        for u in repo.list_users(session)
        if auth.is_real_password_hash(u.password_hash)
    ]


def create_staff_user(
    session: Session, *, admin_user_id: int, email: str, password: str, role: str = "staff"
) -> auth.Account:
    repo.require_admin(session, admin_user_id)
    try:
        account = auth.create_user(session, email, password, role=role)
    except auth.AuthError as exc:
        raise AdminError(str(exc)) from exc
    repo.add_audit(
        session,
        user_id=admin_user_id,
        client_id=None,
        action="create_user",
        field_name="role",
        new_value=f"{account.email} ({account.role})",
    )
    session.flush()
    log_event(log, "admin.create_user", admin_user_id=admin_user_id, target_user_id=account.user_id, role=role)
    return account


def set_user_active(session: Session, *, admin_user_id: int, target_user_id: int, is_active: bool) -> None:
    repo.require_admin(session, admin_user_id)
    if admin_user_id == target_user_id and not is_active:
        raise AdminError("You cannot deactivate your own account.")
    user = repo.get_user(session, target_user_id)
    old = "active" if user.is_active else "inactive"
    new = "active" if is_active else "inactive"
    if old == new:
        return
    user.is_active = is_active
    repo.add_audit(
        session,
        user_id=admin_user_id,
        client_id=None,
        action="update_user",
        field_name="is_active",
        old_value=f"{user.email}: {old}",
        new_value=f"{user.email}: {new}",
    )
    session.flush()
    log_event(log, "admin.set_user_active", admin_user_id=admin_user_id, target_user_id=target_user_id,
              is_active=is_active)


def create_client(session: Session, *, admin_user_id: int, name: str, gstin: str):
    repo.require_admin(session, admin_user_id)
    clean_name = (name or "").strip()
    clean_gstin = (gstin or "").strip().upper()
    if not clean_name:
        raise AdminError("Enter the client's name.")
    problem = explain_problem(clean_gstin) if clean_gstin else "Enter the client's GSTIN."
    if problem:
        raise AdminError(problem)
    client = repo.get_or_create_client(session, clean_name, clean_gstin)
    repo.add_audit(
        session,
        user_id=admin_user_id,
        client_id=client.client_id,
        action="create_client",
        new_value=f"{client.client_name} ({client.gstin})",
    )
    session.flush()
    log_event(log, "admin.create_client", admin_user_id=admin_user_id, client_id=client.client_id)
    return client


def list_clients(session: Session, *, admin_user_id: int):
    repo.require_admin(session, admin_user_id)
    return repo.list_all_clients(session)


def list_assignments(session: Session, *, admin_user_id: int) -> list[dict]:
    repo.require_admin(session, admin_user_id)
    return [
        {
            "user_id": u.user_id,
            "email": u.email,
            "role": u.role,
            "client_id": c.client_id,
            "client_name": c.client_name,
            "gstin": c.gstin,
        }
        for u, c in repo.list_assignments(session)
    ]


def assign_client(session: Session, *, admin_user_id: int, target_user_id: int, client_id: int) -> None:
    repo.require_admin(session, admin_user_id)
    user = repo.get_user(session, target_user_id)
    client = repo.system_get_client(session, client_id)
    repo.assign_client(session, target_user_id, client_id)
    repo.add_audit(
        session,
        user_id=admin_user_id,
        client_id=client_id,
        action="assign_client",
        new_value=f"{user.email} -> {client.client_name}",
    )
    session.flush()
    log_event(log, "admin.assign_client", admin_user_id=admin_user_id, target_user_id=target_user_id,
              client_id=client_id)


def unassign_client(session: Session, *, admin_user_id: int, target_user_id: int, client_id: int) -> None:
    repo.require_admin(session, admin_user_id)
    user = repo.get_user(session, target_user_id)
    client = repo.system_get_client(session, client_id)
    removed = repo.unassign_client(session, target_user_id, client_id)
    if removed:
        repo.add_audit(
            session,
            user_id=admin_user_id,
            client_id=client_id,
            action="unassign_client",
            old_value=f"{user.email} -> {client.client_name}",
        )
        session.flush()
        log_event(log, "admin.unassign_client", admin_user_id=admin_user_id, target_user_id=target_user_id,
                  client_id=client_id)


def audit_log(
    session: Session,
    *,
    admin_user_id: int,
    client_id: int | None = None,
    actor_user_id: int | None = None,
    action: str | None = None,
    limit: int = 500,
) -> list[dict]:
    return repo.list_audit_log(
        session,
        admin_user_id=admin_user_id,
        client_id=client_id,
        actor_user_id=actor_user_id,
        action=action,
        limit=limit,
    )

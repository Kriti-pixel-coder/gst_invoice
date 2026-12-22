"""Audit log rows are strictly append-only at both ORM and SQLite database levels."""

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError

from app.services import auth
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import AuditLog


def _seed_audit(engine) -> int:
    with session_scope(engine) as s:
        user = auth.create_user(s, "a@firm.in", "correct horse battery", role="admin")
        return s.scalar(select(AuditLog.audit_id).where(AuditLog.user_id == user.user_id)) or _add_row(s, user.user_id)


def _add_row(session, user_id: int) -> int:
    repo.add_audit(session, user_id=user_id, client_id=None, action="login", new_value="a@firm.in")
    session.flush()
    return session.scalar(select(AuditLog.audit_id).order_by(AuditLog.audit_id.desc()).limit(1))


def test_orm_cannot_update_or_delete_audit_rows(engine):
    audit_id = _seed_audit(engine)
    with pytest.raises(RuntimeError, match="append-only"):
        with session_scope(engine) as s:
            row = s.get(AuditLog, audit_id)
            row.new_value = "tampered"

    with pytest.raises(RuntimeError, match="append-only"):
        with session_scope(engine) as s:
            row = s.get(AuditLog, audit_id)
            s.delete(row)


def test_database_triggers_block_sql_update_and_delete_on_audit_log(engine):
    audit_id = _seed_audit(engine)
    with pytest.raises(IntegrityError, match="append-only"):
        with session_scope(engine) as s:
            s.execute(update(AuditLog).where(AuditLog.audit_id == audit_id).values(new_value="tampered"))

    with pytest.raises(IntegrityError, match="append-only"):
        with session_scope(engine) as s:
            s.execute(delete(AuditLog).where(AuditLog.audit_id == audit_id))

    with pytest.raises(IntegrityError, match="append-only"):
        with session_scope(engine) as s:
            s.execute(text("DELETE FROM audit_log"))

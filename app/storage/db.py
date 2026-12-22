"""Open the database and hand out sessions."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from .tables import AuditLog, Base

DEFAULT_URL = "sqlite:///gst_inbox.db"


@event.listens_for(Session, "before_flush")
def _enforce_audit_append_only(session, _flush_context, _instances):
    """Prevent any ORM update or deletion on AuditLog rows."""
    for obj in session.deleted:
        if isinstance(obj, AuditLog):
            raise RuntimeError("AuditLog rows are append-only and cannot be deleted.")
    for obj in session.dirty:
        if isinstance(obj, AuditLog) and session.is_modified(obj, include_collections=False):
            raise RuntimeError("AuditLog rows are append-only and cannot be modified.")


def make_engine(url: str | None = None):
    load_dotenv()
    resolved = url or os.getenv("DATABASE_URL", DEFAULT_URL)
    is_sqlite = resolved.startswith("sqlite:")
    if resolved.startswith("sqlite:///") and ":memory:" not in resolved:
        Path(resolved.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    connect_args = {"timeout": 30, "check_same_thread": False} if is_sqlite else {}
    engine = create_engine(resolved, connect_args=connect_args)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def _configure_sqlite(dbapi_connection, _record):
            dbapi_connection.execute("PRAGMA foreign_keys=ON")
            dbapi_connection.execute("PRAGMA busy_timeout=30000")
            try:
                dbapi_connection.execute("PRAGMA journal_mode=WAL")
                dbapi_connection.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.OperationalError:
                pass  # another non-WAL connection may still be open; retry at init_db or next connect
    return engine


def _ensure_sqlite_migrations(engine) -> None:
    """Safely add new columns to existing SQLite tables and enforce append-only triggers."""
    inspector = inspect(engine)
    if "users" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("users")}
        with engine.begin() as conn:
            if "failed_attempts" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0"))
            if "locked_until" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN locked_until DATETIME"))
    if engine.dialect.name == "sqlite" and "audit_log" in inspector.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TRIGGER IF NOT EXISTS prevent_audit_log_update "
                "BEFORE UPDATE ON audit_log BEGIN "
                "SELECT RAISE(ABORT, 'audit_log rows are append-only and cannot be updated'); "
                "END;"
            ))
            conn.execute(text(
                "CREATE TRIGGER IF NOT EXISTS prevent_audit_log_delete "
                "BEFORE DELETE ON audit_log BEGIN "
                "SELECT RAISE(ABORT, 'audit_log rows are append-only and cannot be deleted'); "
                "END;"
            ))


def init_db(engine) -> None:
    """Create any missing tables and append-only protections. Safe to call every start-up."""
    Base.metadata.create_all(engine)
    _ensure_sqlite_migrations(engine)


@contextmanager
def session_scope(engine):
    """One unit of work: saved if it finishes, undone if anything raises."""
    session = sessionmaker(engine, expire_on_commit=False)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

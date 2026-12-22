"""Admin screen tests and logout audit logging in Streamlit AppTest."""

from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from app.services import auth
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import AuditLog, Client

from .test_login import GOOD, _door, _fill, _press


def _admin_page(db_url, user_id):
    from app.storage.db import make_engine
    from app.web.pages import admin
    engine = make_engine(db_url)
    admin.render(engine, user_id)


def test_non_admin_cannot_open_admin_screen(engine):
    with session_scope(engine) as s:
        staff = auth.create_user(s, "staff@firm.in", GOOD, role="staff")
    at = AppTest.from_function(_admin_page, args=(str(engine.url), staff.user_id), default_timeout=30).run()
    assert any("Administrator access is required" in e.value for e in at.error)


def test_admin_can_add_client_create_staff_assign_and_view_audit_log(engine):
    with session_scope(engine) as s:
        adm = auth.create_user(s, "admin@firm.in", GOOD, role="admin")
    at = AppTest.from_function(_admin_page, args=(str(engine.url), adm.user_id), default_timeout=30).run()
    assert not at.exception

    # Create a staff user in tab 1
    _fill(at, Email="priya@firm.in", Password="priya-password-123", **{"Repeat password": "priya-password-123"})
    at = _press(at, "Create account")
    assert not at.exception

    # Add a client in tab 2
    _fill(at, **{"Client name": "Acme Goods", "Client GSTIN": "27AAPFU0939F1ZV"})
    at = _press(at, "Add client")
    assert not at.exception

    with session_scope(engine) as s:
        priya = auth.authenticate(s, "priya@firm.in", "priya-password-123")
        assert priya is not None and priya.role == "staff"
        client = s.scalar(select(Client).where(Client.gstin == "27AAPFU0939F1ZV"))
        assert client is not None and client.client_name == "Acme Goods"

    # Assign client in tab 1
    at = _press(at, "Assign client")
    assert not at.exception
    with session_scope(engine) as s:
        visible = repo.list_clients_for_user(s, priya.user_id)
        assert [c.client_name for c in visible] == ["Acme Goods"]
        actions = {a.action for a in s.scalars(select(AuditLog))}
        assert {"create_user", "create_client", "assign_client"}.issubset(actions)


def test_login_and_logout_write_audit_rows(engine):
    with session_scope(engine) as s:
        auth.create_user(s, "a@firm.in", GOOD)
    at = _press(_fill(AppTest.from_function(_door, args=(str(engine.url),), default_timeout=30).run(),
                      Email="a@firm.in", Password=GOOD), "Sign in")
    at = _press(at, "Sign out")
    with session_scope(engine) as s:
        actions = [a.action for a in s.scalars(select(AuditLog).order_by(AuditLog.audit_id))]
        assert actions == ["login", "logout"]

"""The sign-in door, run in Streamlit's test runner against an empty database."""

import pytest
from streamlit.testing.v1 import AppTest

from app.services import auth
from app.storage.db import session_scope

GOOD = "correct horse battery"


def _door(db_url):
    import streamlit as st
    from app.storage.db import make_engine
    from app.web.session import account_box, require_login
    engine = make_engine(db_url)
    account = require_login(engine)
    account_box(engine, account)
    st.write(f"INSIDE as {account.email}")


@pytest.fixture
def door(engine):
    return lambda: AppTest.from_function(_door, args=(str(engine.url),), default_timeout=30).run()


def _fill(at, **values):
    for label, value in values.items():
        next(t for t in at.text_input if t.label == label).set_value(value)
    return at


def _press(at, label):
    return next(b for b in at.button if b.label == label).click().run()


def test_first_visit_creates_the_admin_then_later_visits_need_a_password(engine, door):
    at = door()
    assert "No accounts exist yet" in at.info[0].value and not at.markdown
    _fill(at, **{"Email": "a@firm.in", "Password": GOOD, "Repeat the password": "different one here"})
    at = _press(at, "Create account")
    assert "not the same" in at.error[0].value
    _fill(at, **{"Repeat the password": GOOD})
    at = _press(at, "Create account")
    assert any("INSIDE as a@firm.in" in m.value for m in at.markdown)
    with session_scope(engine) as s:
        assert auth.authenticate(s, "a@firm.in", GOOD).role == "admin"
    assert door().text_input[0].label == "Email"       # a new browser tab is asked to sign in


def test_wrong_password_is_refused_with_no_hint_and_locks_after_five(engine, door):
    with session_scope(engine) as s:
        auth.create_user(s, "a@firm.in", GOOD)
    at = door()
    for _ in range(4):
        _fill(at, Email="a@firm.in", Password="wrong wrong wrong")
        at = _press(at, "Sign in")
        assert at.error[0].value == "That email and password do not match."
    _fill(at, Email="a@firm.in", Password="wrong wrong wrong")
    at = _press(at, "Sign in")
    assert "Too many wrong attempts" in at.error[0].value
    _fill(at, Email="a@firm.in", Password=GOOD)                  # even the right password waits
    assert next(b for b in at.button if b.label == "Sign in").disabled


def test_sign_in_change_password_and_sign_out(engine, door):
    with session_scope(engine) as s:
        auth.create_user(s, "a@firm.in", GOOD)
    at = _fill(door(), Email="a@firm.in", Password=GOOD)
    at = _press(at, "Sign in")
    assert any("INSIDE as a@firm.in" in m.value for m in at.markdown)
    assert any("Signed in as a@firm.in (staff)" in c.value for c in at.sidebar.caption)
    _fill(at, **{"Current password": GOOD, "New password": "another long password"})
    at = _press(at, "Change password")
    assert at.success[0].value == "Password changed."
    at = _press(at, "Sign out")
    assert at.text_input[0].label == "Email" and not any("INSIDE" in m.value for m in at.markdown)


def test_an_account_deactivated_mid_session_is_signed_out(engine, door):
    with session_scope(engine) as s:
        auth.create_user(s, "a@firm.in", GOOD)
        auth.create_user(s, "b@firm.in", GOOD)
    at = _press(_fill(door(), Email="a@firm.in", Password=GOOD), "Sign in")
    with session_scope(engine) as s:
        from app.storage.tables import User
        s.query(User).filter(User.email == "a@firm.in").update({"is_active": False})
    at.run()
    assert at.text_input[0].label == "Email"

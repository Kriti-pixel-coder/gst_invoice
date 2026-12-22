"""Who is using the app and which client they are working on.

`require_login` is the only door into the app: it draws the sign-in form (or, on a brand-new
database, the "create the first account" form) and stops the page until someone is signed in.
"""

import os
import time
from dataclasses import dataclass
from pathlib import Path

import streamlit as st
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.services import auth
from app.storage.db import session_scope
from app.storage.tables import User

DEMO_EMAIL = "staff@demo.local"
MAX_FAILURES = auth.MAX_FAILURES
LOCK_SECONDS = auth.LOCK_SECONDS
_USER = "signed_in_user_id"


@dataclass
class Ctx:
    """Everything a page needs. Pages receive this and never read global state."""
    engine: object
    user_id: int
    user_email: str
    client_id: int
    client_name: str
    upload_dir: Path
    max_mb: int
    samples_dir: Path
    user_role: str = "staff"


def ensure_demo_user(engine) -> tuple[int, str]:
    """Kept for demo and test tooling. The app itself no longer uses it: the demo user has no
    password, so it cannot sign in."""
    with session_scope(engine) as session:
        user = session.scalar(select(User).where(User.email == DEMO_EMAIL))
        if user is None:
            user = User(email=DEMO_EMAIL, role="staff", password_hash="!")
            session.add(user)
            session.flush()
        return user.user_id, user.email


def folders_from_env() -> tuple[Path, int, Path]:
    return (Path(os.getenv("UPLOAD_DIR", "data/uploads")), int(os.getenv("MAX_UPLOAD_MB", "10")),
            Path(os.getenv("SAMPLES_DIR", "data/samples")))


def _sign_in(account: auth.Account) -> None:
    st.session_state.clear()
    st.session_state[_USER] = account.user_id
    st.rerun()


def _first_account_form(engine) -> None:
    st.title("GST Invoice Inbox")
    st.info("No accounts exist yet. Create the first one; it will be the administrator.")
    with st.form("first-account"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        again = st.text_input("Repeat the password", type="password")
        if st.form_submit_button("Create account"):
            if password != again:
                st.error("The two passwords are not the same.")
            else:
                try:
                    with session_scope(engine) as s:
                        account = auth.create_user(s, email, password, role="admin")
                except auth.AuthError as error:
                    st.error(str(error))
                else:
                    _sign_in(account)


def _login_form(engine) -> None:
    st.title("GST Invoice Inbox")
    locked_for = int(st.session_state.get("locked_until", 0) - time.time())
    with st.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        pressed = st.form_submit_button("Sign in", disabled=locked_for > 0)
    if locked_for > 0:
        st.error(f"Too many wrong attempts. Try again in {locked_for} seconds.")
    elif pressed:
        result = None
        for attempt in range(3):
            try:
                with session_scope(engine) as s:
                    result = auth.login(s, email, password)
                break
            except OperationalError:
                if attempt == 2:
                    st.error("The database is temporarily busy. Please wait a moment and try again.")
                    return
                time.sleep(0.15 * (attempt + 1))
        if result.account:
            _sign_in(result.account)
        if result.locked_seconds > 0:
            st.session_state.update(failures=0, locked_until=time.time() + result.locked_seconds)
            st.rerun()
        failures = st.session_state.get("failures", 0) + 1
        st.session_state["failures"] = failures
        if failures >= MAX_FAILURES:
            st.session_state.update(failures=0, locked_until=time.time() + LOCK_SECONDS)
            st.rerun()
        st.error("That email and password do not match.")


def require_login(engine) -> auth.Account:
    """The signed-in account, or draw the sign-in screen and stop the page."""
    user_id = st.session_state.get(_USER)
    if user_id is not None:
        with session_scope(engine) as s:
            account = auth.load_account(s, user_id)
        if account:
            return account
        st.session_state.clear()          # the account was removed/deactivated while the tab was open
    with session_scope(engine) as s:
        first_run = not auth.has_real_accounts(s)
    (_first_account_form if first_run else _login_form)(engine)
    st.stop()


def account_box(engine, account: auth.Account) -> None:
    """Sidebar: who is signed in, change password, sign out."""
    st.sidebar.caption(f"Signed in as {account.email} ({account.role})")
    with st.sidebar.expander("Change password"):
        with st.form("change-password", clear_on_submit=True):
            current = st.text_input("Current password", type="password")
            new = st.text_input("New password", type="password")
            if st.form_submit_button("Change password"):
                try:
                    with session_scope(engine) as s:
                        auth.change_password(s, account.user_id, current, new)
                    st.success("Password changed.")
                except auth.AuthError as error:
                    st.error(str(error))
    if st.sidebar.button("Sign out"):
        try:
            with session_scope(engine) as s:
                auth.record_logout(s, account.user_id)
        except OperationalError:
            pass
        st.session_state.clear()
        st.rerun()

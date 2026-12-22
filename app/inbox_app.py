"""The GST invoice inbox. Run from the project root:

    streamlit run app/inbox_app.py
"""

import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `app.` imports work

import streamlit as st
from dotenv import load_dotenv

from app.logging_config import configure_logging, log_event
from app.services import admin as admin_svc
from app.storage import repositories as repo
from app.storage.db import init_db, make_engine, session_scope
from app.web.pages import admin, dashboard, exports, invoices, review, upload
from app.web.session import Ctx, account_box, folders_from_env, require_login
from tools.bootstrap import ensure_admin

load_dotenv()
configure_logging()
log = logging.getLogger(__name__)
st.set_page_config(page_title="GST Invoice Inbox", layout="wide")


@st.cache_resource
def get_engine():
    engine = make_engine()
    init_db(engine)
    # Create the admin from secrets, so a fresh or reset database is never open to the first visitor.
    email = os.getenv("ADMIN_EMAIL", "").strip()
    password = os.getenv("ADMIN_PASSWORD", "").strip()
    ensure_admin(engine, email, password)
    return engine


def _add_client_box(engine, admin_user_id: int) -> None:
    with st.sidebar.expander("Add a client"):
        name = st.text_input("Client name", key="new-client-name")
        gstin = st.text_input("Client GSTIN", key="new-client-gstin", max_chars=15).strip().upper()
        if st.button("Add client"):
            try:
                with session_scope(engine) as s:
                    admin_svc.create_client(s, admin_user_id=admin_user_id, name=name, gstin=gstin)
                st.rerun()
            except (admin_svc.AdminError, repo.AccessDeniedError) as error:
                st.error(str(error))


def _render_safe(fn, *, user_id: int, client_id: int | None = None) -> None:
    """Catch unexpected errors cleanly so staff see a clear message instead of a traceback."""
    try:
        fn()
    except repo.AccessDeniedError:
        st.error("You do not have permission to access this client or resource.")
    except repo.NotFoundError:
        st.error("The requested record could not be found.")
    except Exception as exc:
        log_event(log, "web.unhandled_error", level=logging.ERROR,
                  user_id=user_id, client_id=client_id, error_type=type(exc).__name__)
        st.error("Something went wrong loading this screen. The error has been logged.")


engine = get_engine()
account = require_login(engine)          # stops here until someone is signed in
user_id, user_email, user_role = account.user_id, account.email, account.role
upload_dir, max_mb, samples_dir = folders_from_env()

st.sidebar.title("GST Invoice Inbox")
with session_scope(engine) as s:
    # Admins see every client; staff see only clients assigned to them in `assignments`.
    clients = [(c.client_id, c.client_name) for c in repo.list_clients_for_user(s, user_id)]
if clients:
    client_ids = [c[0] for c in clients]
    pending_client = st.session_state.pop("jump_client_id", None)
    if pending_client in client_ids:
        st.session_state["sidebar_client_id"] = pending_client
    client_id = st.sidebar.selectbox(
        "Client", client_ids, format_func=dict(clients).get, key="sidebar_client_id"
    )
else:
    client_id = None

if user_role == "admin":
    _add_client_box(engine, user_id)
account_box(engine, account)

pages = []
if client_id is not None:
    ctx = Ctx(engine, user_id, user_email, client_id, dict(clients)[client_id],
              upload_dir, max_mb, samples_dir, user_role=user_role)
    review_page = st.Page(
        lambda: _render_safe(lambda: review.render(ctx), user_id=user_id, client_id=client_id),
        title="Review", url_path="review",
    )
    pages.extend([
        st.Page(lambda: _render_safe(lambda: dashboard.render(ctx), user_id=user_id, client_id=client_id),
                title="Dashboard", url_path="dashboard", default=True),
        st.Page(lambda: _render_safe(lambda: invoices.render(engine, user_id, review_page=review_page), user_id=user_id),
                title="Invoices by Client", url_path="invoices"),
        st.Page(lambda: _render_safe(lambda: upload.render(ctx), user_id=user_id, client_id=client_id),
                title="Upload", url_path="upload"),
        review_page,
        st.Page(lambda: _render_safe(lambda: exports.render(ctx), user_id=user_id, client_id=client_id),
                title="Exports", url_path="exports"),
    ])
if user_role == "admin":
    pages.append(
        st.Page(lambda: _render_safe(lambda: admin.render(engine, user_id), user_id=user_id),
                title="Admin", url_path="admin", default=(client_id is None))
    )

if not pages:
    st.title("GST Invoice Inbox")
    st.info("No clients are assigned to your account yet. Ask an administrator to assign one.")
    st.stop()

st.navigation(pages).run()

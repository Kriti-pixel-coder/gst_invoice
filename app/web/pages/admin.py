"""Admin: manage staff accounts, assign clients, and view the immutable audit log."""

import pandas as pd
import streamlit as st

from app.services import admin as admin_svc
from app.services.auth import ROLES
from app.storage.db import session_scope
from app.storage.repositories import AccessDeniedError


def render(engine, admin_user_id: int) -> None:
    st.title("Administration")
    try:
        with session_scope(engine) as s:
            users = admin_svc.list_users(s, admin_user_id=admin_user_id)
            clients = admin_svc.list_clients(s, admin_user_id=admin_user_id)
            assignments = admin_svc.list_assignments(s, admin_user_id=admin_user_id)
    except AccessDeniedError:
        st.error("Administrator access is required to view this page.")
        return

    tab_staff, tab_clients, tab_audit = st.tabs(["Staff & assignments", "Clients", "Audit log"])

    with tab_staff:
        st.subheader("Add staff or admin account")
        with st.form("admin-create-user", clear_on_submit=True):
            c1, c2 = st.columns(2)
            email = c1.text_input("Email")
            role = c2.selectbox("Role", list(ROLES))
            password = c1.text_input("Password", type="password")
            again = c2.text_input("Repeat password", type="password")
            if st.form_submit_button("Create account", type="primary"):
                if password != again:
                    st.error("The two passwords are not the same.")
                else:
                    try:
                        with session_scope(engine) as s:
                            created = admin_svc.create_staff_user(
                                s, admin_user_id=admin_user_id, email=email, password=password, role=role
                            )
                        st.success(f"Created {created.role} account for {created.email}.")
                        st.rerun()
                    except (admin_svc.AdminError, AccessDeniedError) as error:
                        st.error(str(error))

        st.subheader("Accounts")
        if users:
            st.dataframe(pd.DataFrame([
                {
                    "Email": u["email"],
                    "Role": u["role"],
                    "Status": "Active" if u["is_active"] else "Disabled",
                    "Locked": "Yes" if u["locked"] else "No",
                }
                for u in users
            ]), hide_index=True)
            other_users = [u for u in users if u["user_id"] != admin_user_id]
            if other_users:
                with st.form("admin-toggle-user"):
                    target = st.selectbox(
                        "Enable or disable account",
                        [u["user_id"] for u in other_users],
                        format_func=lambda uid: next(
                            f"{u['email']} ({'Active' if u['is_active'] else 'Disabled'})"
                            for u in other_users if u["user_id"] == uid
                        ),
                    )
                    target_obj = next(u for u in other_users if u["user_id"] == target)
                    label = "Disable account" if target_obj["is_active"] else "Enable account"
                    if st.form_submit_button(label):
                        try:
                            with session_scope(engine) as s:
                                admin_svc.set_user_active(
                                    s, admin_user_id=admin_user_id, target_user_id=target,
                                    is_active=not target_obj["is_active"],
                                )
                            st.rerun()
                        except (admin_svc.AdminError, AccessDeniedError) as error:
                            st.error(str(error))

        st.subheader("Assign clients to staff")
        staff_users = [u for u in users if u["role"] == "staff" and u["is_active"]]
        if not staff_users:
            st.info("Create an active staff account above to assign clients.")
        elif not clients:
            st.info("Add clients in the Clients tab first.")
        else:
            with st.form("admin-assign-client"):
                sc, cc = st.columns(2)
                staff_id = sc.selectbox(
                    "Staff member",
                    [u["user_id"] for u in staff_users],
                    format_func=lambda uid: next(u["email"] for u in staff_users if u["user_id"] == uid),
                )
                client_id = cc.selectbox(
                    "Client",
                    [c.client_id for c in clients],
                    format_func=lambda cid: next(c.client_name for c in clients if c.client_id == cid),
                )
                if st.form_submit_button("Assign client", type="primary"):
                    try:
                        with session_scope(engine) as s:
                            admin_svc.assign_client(
                                s, admin_user_id=admin_user_id, target_user_id=staff_id, client_id=client_id
                            )
                        st.success("Client assigned.")
                        st.rerun()
                    except (admin_svc.AdminError, AccessDeniedError) as error:
                        st.error(str(error))

        st.subheader("Current assignments")
        if assignments:
            st.dataframe(pd.DataFrame([
                {"Staff": a["email"], "Client": a["client_name"], "GSTIN": a["gstin"]}
                for a in assignments
            ]), hide_index=True)
            with st.form("admin-unassign-client"):
                idx = st.selectbox(
                    "Remove assignment",
                    list(range(len(assignments))),
                    format_func=lambda i: f"{assignments[i]['email']} -> {assignments[i]['client_name']}",
                )
                if st.form_submit_button("Remove assignment"):
                    chosen = assignments[idx]
                    with session_scope(engine) as s:
                        admin_svc.unassign_client(
                            s, admin_user_id=admin_user_id,
                            target_user_id=chosen["user_id"], client_id=chosen["client_id"],
                        )
                    st.rerun()
        else:
            st.caption("No client assignments yet. Admins can access all clients; staff see only assigned clients.")

    with tab_clients:
        st.subheader("Add a client")
        with st.form("admin-add-client", clear_on_submit=True):
            name = st.text_input("Client name")
            gstin = st.text_input("Client GSTIN", max_chars=15)
            if st.form_submit_button("Add client", type="primary"):
                try:
                    with session_scope(engine) as s:
                        c = admin_svc.create_client(s, admin_user_id=admin_user_id, name=name, gstin=gstin)
                    st.success(f"Client '{c.client_name}' ready.")
                    st.rerun()
                except (admin_svc.AdminError, AccessDeniedError) as error:
                    st.error(str(error))

        st.subheader("All clients")
        if clients:
            st.dataframe(pd.DataFrame([
                {"Client": c.client_name, "GSTIN": c.gstin, "State": c.state_code}
                for c in clients
            ]), hide_index=True)
        else:
            st.caption("No clients yet.")

    with tab_audit:
        st.subheader("Audit log (append-only)")
        st.caption("Every login, logout, field edit, approval, rejection, export, and admin change.")
        f1, f2 = st.columns(2)
        action_filter = f1.selectbox(
            "Filter by action",
            ["All", "login", "logout", "login_failed", "lockout", "edit", "reopen",
             "auto_correct", "confirm_correct", "accept_warning", "approve", "auto_approve",
             "reject", "export", "create_user", "update_user", "create_client", "assign_client", "unassign_client"],
        )
        client_options = [None] + [c.client_id for c in clients]
        client_labels = {None: "All clients", **{c.client_id: c.client_name for c in clients}}
        client_filter = f2.selectbox("Filter by client", client_options, format_func=client_labels.get)
        with session_scope(engine) as s:
            rows = admin_svc.audit_log(
                s,
                admin_user_id=admin_user_id,
                client_id=client_filter,
                action=None if action_filter == "All" else action_filter,
            )
        if rows:
            st.dataframe(pd.DataFrame([
                {
                    "When": r["when"].strftime("%Y-%m-%d %H:%M:%S") if r["when"] else "",
                    "Who": r["who"],
                    "Action": r["action"],
                    "Client": r["client"],
                    "Invoice": r["invoice"],
                    "Field": r["field"],
                    "Before": r["old"],
                    "After": r["new"],
                }
                for r in rows
            ]), hide_index=True)
        else:
            st.info("No audit entries match this filter.")

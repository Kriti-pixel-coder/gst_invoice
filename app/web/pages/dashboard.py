"""Dashboard: how many documents are in each state, what needs attention, and system health."""

import pandas as pd
import streamlit as st

from app.domain import status
from app.services.health import run_health_checks
from app.storage import repositories as repo
from app.storage.db import session_scope

LABELS = {status.QUEUED: "Queued", status.PROCESSING: "Processing", status.NEEDS_REVIEW: "Needs review",
          status.APPROVED: "Approved", status.REJECTED: "Rejected", status.FAILED: "Failed"}


def _queue_table(rows):
    return pd.DataFrame([{
        "File": r["file_name"], "Supplier": r["supplier_name"] or "", "Invoice no": r["invoice_number"] or "",
        "Total": "" if r["invoice_total"] is None else f"{r['invoice_total']:,.2f}",
        "Errors": r["open_errors"], "Warnings": r["open_warnings"],
    } for r in rows])


def render(ctx) -> None:
    st.title(f"Dashboard: {ctx.client_name}")
    with session_scope(ctx.engine) as s:
        scope = repo.for_client(s, ctx.user_id, ctx.client_id)
        counts = scope.status_counts()
        review = scope.list_documents([status.NEEDS_REVIEW])
        failed = scope.list_documents([status.FAILED])
        findings = scope.finding_counts()
        activity = scope.recent_activity()

    if sum(counts.values()) == 0:
        st.info("No invoices yet. Open **Upload** to add some.")
    columns = st.columns(len(status.ALL))
    for column, name in zip(columns, status.ALL):
        column.metric(LABELS[name], counts[name])
    st.bar_chart(pd.DataFrame({"Documents": [counts[n] for n in status.ALL]}, index=[LABELS[n] for n in status.ALL]))

    st.subheader("Needs review")
    if review:
        st.caption("Open **Review** to fix or approve these.")
        st.dataframe(_queue_table(review), hide_index=True)
    else:
        st.success("Nothing is waiting for review.")

    if failed:
        st.subheader("Could not be read")
        st.dataframe(pd.DataFrame([{"File": r["file_name"], "Why": r["failure_reason"]} for r in failed]), hide_index=True)

    st.subheader("Why invoices were flagged")
    if findings:
        st.dataframe(pd.DataFrame(findings, columns=["Rule", "Severity", "Invoices"]), hide_index=True)
    else:
        st.caption("No open findings.")

    st.subheader("Recent activity")
    if activity:
        st.dataframe(pd.DataFrame([{
            "When": a["when"].strftime("%d-%b %H:%M"), "Who": a["who"], "Action": a["action"],
            "Invoice": a["invoice"] or "", "Detail": f"{a['field'] or ''} {a['new'] or ''}".strip(),
        } for a in activity]), hide_index=True)
    else:
        st.caption("Nothing has happened yet.")

    st.subheader("System status")
    for check in run_health_checks(ctx.engine, ctx.upload_dir):
        (st.success if check.ok else st.error)(f"**{check.name}:** {check.detail}")

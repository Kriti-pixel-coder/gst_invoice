"""Review: the original document beside the extracted fields, with every failed rule explained."""

import logging

import pandas as pd
import streamlit as st

from app.domain import status
from app.logging_config import log_event
from app.services.edit import HEADER_LABELS, ITEM_LABELS, EditError, apply_edits, show
from app.services.ingest import retry_document
from app.services.review import (
    ReviewError, accept_warning, approve_invoice, confirm_error_as_correct, reject_document,
)
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.web import preview

log = logging.getLogger(__name__)

FILTERS = {
    "Needs review": [status.NEEDS_REVIEW],
    "Could not be read": [status.FAILED],
    "Approved": [status.APPROVED],
    "Rejected": [status.REJECTED],
    "Everything": None,
}
BADGE = {
    status.NEEDS_REVIEW: "Needs review",
    status.APPROVED: "Approved",
    status.REJECTED: "Rejected",
    status.FAILED: "Could not be read",
    status.QUEUED: "Queued",
    status.PROCESSING: "Processing",
}


def _label(row) -> str:
    err = f"{row['open_errors']} error(s)"
    warn = f"{row['open_warnings']} warning(s)"
    inv_no = row["invoice_number"] or "no invoice #"
    return f"{row['file_name']}  |  {row['supplier_name'] or 'unknown supplier'}  |  {inv_no}  |  {err}, {warn}"


def _load(ctx, document_id):
    """Everything the screen shows, copied out of the database so no session stays open."""
    with session_scope(ctx.engine) as s:
        scope = repo.for_client(s, ctx.user_id, ctx.client_id)
        doc = scope.get_document(document_id)
        data = {
            "file_name": doc.file_name,
            "file_type": doc.file_type,
            "status": doc.status,
            "failure_reason": doc.failure_reason,
            "invoice_id": None,
        }
        if doc.invoice:
            inv = doc.invoice
            data.update(
                invoice_id=inv.invoice_id,
                extracted_by=inv.extracted_by,
                header={name: show(getattr(inv, name)) for name in HEADER_LABELS},
                items=[{"line_no": i.line_no, **{n: show(getattr(i, n)) for n in ITEM_LABELS}} for i in inv.items],
                findings=[
                    {
                        "id": v.validation_id,
                        "rule": v.rule_id,
                        "field": v.field,
                        "severity": v.severity,
                        "message": v.message,
                    }
                    for v in scope.open_validations(inv.invoice_id)
                ],
                audit=scope.audit_for_invoice(inv.invoice_id),
            )
        return data


def _show_original(ctx, document_id) -> None:
    preview.render_document_inline(
        ctx.engine, user_id=ctx.user_id, client_id=ctx.client_id, document_id=document_id,
        key_prefix="review",
    )


def _save(ctx, data, header_inputs, items_table, version_key) -> None:
    header = {n: v for n, v in header_inputs.items() if v != data["header"][n]}
    items = []
    for original, edited in zip(data["items"], items_table.to_dict("records")):
        items += [
            (original["line_no"], n, str(edited[n]))
            for n in ITEM_LABELS
            if str(edited[n]) != original[n]
            and not (original[n] == "" and str(edited[n]) in ("", "None", "nan"))
        ]
    try:
        with session_scope(ctx.engine) as s:
            result = apply_edits(
                s, user_id=ctx.user_id, client_id=ctx.client_id,
                invoice_id=data["invoice_id"], header=header, items=items,
            )
    except EditError as error:
        st.error(f"Nothing was saved. {error}")
        return
    if not result.changed:
        st.info("Nothing was changed.")
        return
    st.session_state[version_key] = st.session_state.get(version_key, 0) + 1   # refresh the boxes
    st.session_state["review_notice"] = (
        f"Saved {result.changed} change(s) and checked the invoice again."
        + (" It was approved before, so it needs approving again." if result.reopened else "")
    )
    st.rerun()


def _render_findings(ctx, findings: list[dict]) -> list[dict]:
    """Render blocking errors, auto-corrections, and warnings cleanly. Returns errors."""
    errors = [f for f in findings if f["severity"] == "error"]
    warnings = [f for f in findings if f["severity"] != "error"]
    auto_corrs = [f for f in warnings if f["rule"] == "CALCULATION_CORRECTED"]

    st.subheader("What the checks found")
    if not findings:
        st.success("All checks pass.")
        return errors

    if auto_corrs:
        st.info(
            f"Auto-corrected {len(auto_corrs)} calculation mismatch(es) in line items/totals. "
            "Verify the adjusted figures against the original document before approving."
        )

    for f in errors:
        st.error(f"**{f['rule']}** on `{f['field']}`: {f['message']}")
        if st.button("Yes, this is correct (remove error)", key=f"confirm-err-{f['id']}"):
            try:
                with session_scope(ctx.engine) as s:
                    confirm_error_as_correct(
                        s, user_id=ctx.user_id, client_id=ctx.client_id, validation_id=f["id"]
                    )
                st.session_state["review_notice"] = f"Removed {f['rule']} after human verification."
                st.rerun()
            except (ReviewError, repo.NotFoundError) as error:
                st.error(str(error))

    for f in warnings:
        st.warning(f"**{f['rule']}** on `{f['field']}`: {f['message']}")
        if st.button("I have checked this, accept the warning", key=f"accept-{f['id']}"):
            try:
                with session_scope(ctx.engine) as s:
                    accept_warning(s, user_id=ctx.user_id, client_id=ctx.client_id, validation_id=f["id"])
                st.rerun()
            except ReviewError as error:
                st.error(str(error))

    if len(warnings) > 1:
        if st.button("Accept all warnings", key=f"accept-all-{warnings[0]['id']}"):
            try:
                with session_scope(ctx.engine) as s:
                    for w in warnings:
                        accept_warning(s, user_id=ctx.user_id, client_id=ctx.client_id, validation_id=w["id"])
                st.rerun()
            except ReviewError as error:
                st.error(str(error))

    return errors


def render(ctx) -> None:
    st.title(f"Review: {ctx.client_name}")
    if "review_notice" in st.session_state:
        st.success(st.session_state.pop("review_notice"))

    with session_scope(ctx.engine) as s:
        counts = repo.status_counts(s, ctx.client_id, user_id=ctx.user_id)

    filter_counts = {
        "Needs review": counts[status.NEEDS_REVIEW],
        "Could not be read": counts[status.FAILED],
        "Approved": counts[status.APPROVED],
        "Rejected": counts[status.REJECTED],
        "Everything": sum(counts.values()),
    }
    choice = st.radio(
        "Show",
        list(FILTERS),
        format_func=lambda k: f"{k} ({filter_counts[k]})",
        horizontal=True,
    )
    with session_scope(ctx.engine) as s:
        rows = repo.list_documents(s, ctx.client_id, FILTERS[choice], user_id=ctx.user_id)
    if not rows:
        if choice == "Needs review":
            st.success("Nothing here. Everything in this list is done.")
        else:
            st.info("No documents.")
        return

    by_id = {r["document_id"]: r for r in rows}
    doc_ids = list(by_id)
    preselect = st.session_state.pop("review_jump_document_id", None)
    default_idx = doc_ids.index(preselect) if preselect in doc_ids else 0
    document_id = st.selectbox(
        "Document", doc_ids, index=default_idx, format_func=lambda i: _label(by_id[i])
    )
    try:
        data = _load(ctx, document_id)
    except repo.NotFoundError:
        st.error("This document could not be loaded.")
        return

    left, right = st.columns([5, 6])
    with left:
        st.subheader("Original")
        _show_original(ctx, document_id)

    with right:
        st.subheader(data["file_name"])
        method_note = f"  |  Read via: `{data.get('extracted_by', '')}`" if data.get("extracted_by") else ""
        st.caption(f"Status: **{BADGE.get(data['status'], data['status'])}**{method_note}")

        if data["status"] == status.FAILED:
            st.error(f"This file could not be read. {data['failure_reason']}")
            if st.button("Try reading it again"):
                try:
                    with st.spinner("Reading..."):
                        with session_scope(ctx.engine) as s:
                            retry_document(s, user_id=ctx.user_id, client_id=ctx.client_id, document_id=document_id)
                except Exception:
                    st.error("It still could not be read.")
                st.rerun()
        if data["invoice_id"] is None:
            _reject_box(ctx, document_id, data)
            return

        findings = data["findings"]
        errors = _render_findings(ctx, findings)

        version_key = f"version-{data['invoice_id']}"
        version = st.session_state.get(version_key, 0)
        marked = {f["field"]: f["severity"] for f in findings}
        with st.form(f"edit-{data['invoice_id']}-{version}"):
            st.subheader("Fields")
            st.caption("Change any value that does not match the original, then press Save. "
                       "Every change is recorded with your name.")
            inputs, columns = {}, st.columns(2)
            for number, (name, label) in enumerate(HEADER_LABELS.items()):
                tag = {"error": ":red[{}]", "warning": ":orange[{}]"}.get(marked.get(name), "{}")
                inputs[name] = columns[number % 2].text_input(
                    tag.format(label), data["header"][name], key=f"{name}-{data['invoice_id']}-{version}"
                )
            st.subheader(f"Line items ({len(data['items'])})")
            table = st.data_editor(
                pd.DataFrame(data["items"]), hide_index=True, disabled=["line_no"],
                column_config={"line_no": "Line", **{n: st.column_config.TextColumn(l) for n, l in ITEM_LABELS.items()}},
                key=f"items-{data['invoice_id']}-{version}",
            )
            if st.form_submit_button("Save changes", type="primary"):
                _save(ctx, data, inputs, table, version_key)

        st.subheader("Decision")
        approve_col, reject_col = st.columns(2)
        if approve_col.button(
            "Approve invoice", type="primary",
            disabled=bool(errors) or data["status"] == status.APPROVED,
            help="Errors must be fixed first." if errors else None,
        ):
            try:
                with session_scope(ctx.engine) as s:
                    approve_invoice(s, user_id=ctx.user_id, client_id=ctx.client_id, invoice_id=data["invoice_id"])
            except ReviewError as error:
                st.error(str(error))
            else:
                st.session_state["review_notice"] = f"{data['file_name']} approved."
                st.rerun()
        with reject_col:
            _reject_box(ctx, document_id, data)

        with st.expander(f"History ({len(data['audit'])})"):
            if data["audit"]:
                st.dataframe(pd.DataFrame([
                    {
                        "When": a["when"].strftime("%d-%b-%Y %H:%M"),
                        "Who": a["who"],
                        "Action": a["action"],
                        "Field": a["field"] or "",
                        "Before": a["old"] or "",
                        "After": a["new"] or "",
                    }
                    for a in data["audit"]
                ]), hide_index=True)
            else:
                st.caption("No actions yet.")


def _reject_box(ctx, document_id, data) -> None:
    if data["status"] not in (status.NEEDS_REVIEW, status.FAILED):
        return
    reason = st.text_input("Reason for rejecting (for example: duplicate)", key=f"why-{document_id}")
    if st.button("Reject document", key=f"reject-{document_id}", disabled=not reason.strip()):
        try:
            with session_scope(ctx.engine) as s:
                reject_document(
                    s, user_id=ctx.user_id, client_id=ctx.client_id,
                    document_id=document_id, reason=reason.strip(),
                )
            st.session_state["review_notice"] = f"{data['file_name']} rejected and kept for the record."
            st.rerun()
        except ReviewError as error:
            st.error(str(error))

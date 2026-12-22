"""Invoices by Client: unified view of all authorized invoices sorted by client, with in-app viewer."""

from collections import defaultdict

import pandas as pd
import streamlit as st

from app.domain import status
from app.services.edit import HEADER_LABELS, ITEM_LABELS, show
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.web import preview

STATUS_FILTERS = {
    "Everything": None,
    "Needs review": [status.NEEDS_REVIEW],
    "Approved": [status.APPROVED],
    "Rejected": [status.REJECTED],
    "Could not be read": [status.FAILED],
}

STATUS_LABELS = {
    status.QUEUED: "Queued",
    status.PROCESSING: "Processing",
    status.NEEDS_REVIEW: "Needs review",
    status.APPROVED: "Approved",
    status.REJECTED: "Rejected",
    status.FAILED: "Failed",
}


def _rows_df(rows: list[dict], *, include_client: bool) -> pd.DataFrame:
    records = []
    for r in rows:
        item = {}
        if include_client:
            item["Client"] = r["client_name"]
            item["Client GSTIN"] = r["client_gstin"]
        item.update({
            "Invoice Date": r["invoice_date"] or "",
            "Invoice No": r["invoice_number"] or "",
            "Supplier": r["supplier_name"] or "",
            "File": r["file_name"],
            "FY": r["financial_year"],
            "Status": STATUS_LABELS.get(r["status"], r["status"]),
            "Total": "" if r["invoice_total"] is None else f"{r['invoice_total']:,.2f}",
            "Errors": r["open_errors"],
            "Warnings": r["open_warnings"],
        })
        records.append(item)
    return pd.DataFrame(records)


def _doc_label(row: dict) -> str:
    inv_no = row["invoice_number"] or "no invoice #"
    supplier = row["supplier_name"] or "unknown supplier"
    st_label = STATUS_LABELS.get(row["status"], row["status"])
    return f"{row['client_name']}  |  {inv_no}  |  {supplier}  |  {row['file_name']} ({st_label})"


def _load_invoice_detail(engine, user_id: int, client_id: int, document_id: int) -> dict:
    with session_scope(engine) as s:
        scope = repo.for_client(s, user_id, client_id)
        doc = scope.get_document(document_id)
        detail = {
            "client_id": client_id,
            "client_name": scope.client.client_name,
            "document_id": doc.document_id,
            "file_name": doc.file_name,
            "status": doc.status,
            "failure_reason": doc.failure_reason,
            "invoice_id": None,
        }
        if doc.invoice:
            inv = doc.invoice
            detail.update(
                invoice_id=inv.invoice_id,
                extracted_by=inv.extracted_by,
                header={name: show(getattr(inv, name)) for name in HEADER_LABELS},
                items=[{"line_no": i.line_no, **{n: show(getattr(i, n)) for n in ITEM_LABELS}} for i in inv.items],
                findings=[
                    {"rule": v.rule_id, "field": v.field, "severity": v.severity, "message": v.message}
                    for v in scope.open_validations(inv.invoice_id)
                ],
                audit=scope.audit_for_invoice(inv.invoice_id),
            )
        return detail


def _render_invoice_viewer(engine, user_id: int, row: dict, review_page=None) -> None:
    """Open the selected invoice directly inside the app (original document + extracted data)."""
    st.subheader(f"Open invoice: {row['client_name']} — {row['file_name']}")
    detail = _load_invoice_detail(engine, user_id, row["client_id"], row["document_id"])

    left, right = st.columns([5, 6])
    with left:
        st.markdown("**Original invoice**")
        preview.render_document_inline(
            engine,
            user_id=user_id,
            client_id=row["client_id"],
            document_id=row["document_id"],
            show_all_pages=True,
            key_prefix="all-invoices",
        )

    with right:
        method = f"  |  Read via: `{detail.get('extracted_by', '')}`" if detail.get("extracted_by") else ""
        st.caption(f"Status: **{STATUS_LABELS.get(detail['status'], detail['status'])}**{method}")

        if review_page is not None and st.button("Edit / Approve in Review", type="primary", key=f"jump-{detail['document_id']}"):
            st.session_state["jump_client_id"] = detail["client_id"]
            st.session_state["review_jump_document_id"] = detail["document_id"]
            st.switch_page(review_page)

        if detail["status"] == status.FAILED and detail["failure_reason"]:
            st.error(f"Could not be read: {detail['failure_reason']}")

        if detail["invoice_id"] is None:
            st.info("No extracted fields are stored for this file yet.")
            return

        findings = detail["findings"]
        if not findings:
            st.success("All GST checks pass.")
        else:
            for f in findings:
                box = st.error if f["severity"] == "error" else st.warning
                box(f"**{f['rule']}** on `{f['field']}`: {f['message']}")

        st.markdown("**Extracted fields**")
        st.dataframe(
            pd.DataFrame([
                {"Field": label, "Value": detail["header"][name]}
                for name, label in HEADER_LABELS.items()
            ]),
            hide_index=True,
            width="stretch",
        )

        st.markdown(f"**Line items ({len(detail['items'])})**")
        if detail["items"]:
            st.dataframe(pd.DataFrame(detail["items"]), hide_index=True, width="stretch")
        else:
            st.caption("No line items.")

        with st.expander(f"History ({len(detail['audit'])})"):
            if detail["audit"]:
                st.dataframe(
                    pd.DataFrame([
                        {
                            "When": a["when"].strftime("%d-%b-%Y %H:%M"),
                            "Who": a["who"],
                            "Action": a["action"],
                            "Field": a["field"] or "",
                            "Before": a["old"] or "",
                            "After": a["new"] or "",
                        }
                        for a in detail["audit"]
                    ]),
                    hide_index=True,
                    width="stretch",
                )
            else:
                st.caption("No actions yet.")


def render(engine, user_id: int, review_page=None) -> None:
    st.title("Invoices by Client")
    st.caption("View and open any authorized invoice directly inside the app (no download required), sorted by client.")

    col_filter, col_search = st.columns([3, 2])
    choice = col_filter.radio("Status", list(STATUS_FILTERS), horizontal=True)
    search = col_search.text_input("Search (client, supplier, invoice #, file)").strip().lower()

    with session_scope(engine) as s:
        rows = repo.list_invoices_by_client(s, user_id, STATUS_FILTERS[choice])

    if search:
        rows = [
            r for r in rows
            if any(
                search in (r.get(k) or "").lower()
                for k in ("client_name", "client_gstin", "supplier_name", "invoice_number", "file_name")
            )
        ]

    if not rows:
        st.info("No invoices match the current filter.")
        return

    grouped: dict[tuple[int, str, str], list[dict]] = defaultdict(list)
    for r in rows:
        grouped[(r["client_id"], r["client_name"], r["client_gstin"])].append(r)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Clients", len(grouped))
    m2.metric("Total invoices", len(rows))
    m3.metric("Needs review", sum(1 for r in rows if r["status"] == status.NEEDS_REVIEW))
    m4.metric("Approved", sum(1 for r in rows if r["status"] == status.APPROVED))

    by_id = {r["document_id"]: r for r in rows}
    doc_ids = list(by_id)
    if st.session_state.get("invoices_selected_doc_id") not in by_id:
        st.session_state["invoices_selected_doc_id"] = doc_ids[0]

    st.subheader("All invoices (sorted by client)")
    st.dataframe(_rows_df(rows, include_client=True), hide_index=True, width="stretch")

    def _select_doc(doc_id: int) -> None:
        st.session_state["invoices_selected_doc_id"] = doc_id

    st.subheader("Grouped by client")
    for (_, cname, cgstin), items in grouped.items():
        review_n = sum(1 for r in items if r["status"] == status.NEEDS_REVIEW)
        badge = f" — {review_n} need(s) review" if review_n else ""
        with st.expander(f"{cname} ({cgstin}) — {len(items)} invoice(s){badge}", expanded=True):
            st.dataframe(_rows_df(items, include_client=False), hide_index=True, width="stretch")
            for item in items:
                c_info, c_btn = st.columns([5, 1])
                inv_no = item["invoice_number"] or "no invoice #"
                sup = item["supplier_name"] or "unknown supplier"
                st_label = STATUS_LABELS.get(item["status"], item["status"])
                c_info.caption(f"`{item['file_name']}` — {sup} | {inv_no} | {st_label}")
                c_btn.button(
                    "Open",
                    key=f"open-inv-{item['document_id']}",
                    on_click=_select_doc,
                    args=(item["document_id"],),
                )

    selected_id = st.selectbox(
        "Open invoice in app",
        doc_ids,
        format_func=lambda i: _doc_label(by_id[i]),
        key="invoices_selected_doc_id",
    )
    st.divider()
    _render_invoice_viewer(engine, user_id, by_id[selected_id], review_page=review_page)

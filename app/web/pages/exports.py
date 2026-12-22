"""Exports: CSV, monthly purchase register and Tally XML for approved invoices."""

import pandas as pd
import streamlit as st

from app.domain import status
from app.exporters.common import ExportError
from app.exporters.register import MONEY_COLUMNS
from app.exporters.tally_xml import TallyLedgers
from app.services.export import export_csv, export_register, export_tally, preview_register
from app.storage import repositories as repo
from app.storage.db import session_scope

ALL = "All approved invoices"


def _prepare(ctx, key, build) -> None:
    """Make the file once and keep it, so the download button survives the page re-running."""
    try:
        with session_scope(ctx.engine) as s:
            st.session_state[key] = build(s)
    except (ExportError, repo.NotFoundError) as error:
        st.session_state.pop(key, None)
        st.error(str(error))


def _offer(key, label) -> None:
    out = st.session_state.get(key)
    if out is None:
        return
    st.download_button(f"Download {out.name}", out.data, file_name=out.name, mime=out.mime, key=f"dl-{key}")
    st.caption(f"{label}: {out.count} invoice(s).")
    for invoice, why in out.skipped:
        st.warning(f"Left out of the Tally file: {invoice}. Reason: {why}.")
    for group, names in out.ledgers_needed.items():
        with st.expander(f"{group} ({len(names)}) must exist in Tally first"):
            st.write("\n".join(f"- {n}" for n in names))


def render(ctx) -> None:
    st.title(f"Exports: {ctx.client_name}")
    with session_scope(ctx.engine) as s:
        scope = repo.for_client(s, ctx.user_id, ctx.client_id)
        months = scope.approved_months()
        counts = scope.status_counts()
    if not months:
        st.info("Nothing to export yet. Invoices appear here once they are approved.")
        return
    waiting = counts[status.NEEDS_REVIEW] + counts[status.FAILED]
    if waiting:
        st.warning(f"{waiting} document(s) are still waiting in Review or could not be read. "
                   "They are not in any export until they are approved.")

    choice = st.selectbox("Month", [*reversed(months), ALL])
    month = None if choice == ALL else choice
    tag = f"{ctx.client_id}-{month}"

    with session_scope(ctx.engine) as s:
        register = preview_register(s, ctx.client_id, month, user_id=ctx.user_id)
    columns = st.columns(4)
    columns[0].metric("Invoices", len(register.rows))
    columns[1].metric("Taxable value", f"{register.totals['Taxable Value']:,.2f}")
    columns[2].metric("Tax", f"{register.totals['CGST'] + register.totals['SGST'] + register.totals['IGST']:,.2f}")
    columns[3].metric("Invoice total", f"{register.totals['Invoice Total']:,.2f}")
    table = pd.DataFrame([{**r, **{c: f"{r[c]:,.2f}" for c in MONEY_COLUMNS}} for r in register.rows])
    st.dataframe(table, hide_index=True)

    st.subheader("Files")
    csv_col, reg_col, tally_col = st.columns(3)
    with csv_col:
        st.markdown("**CSV of invoices**")
        if st.button("Prepare invoice CSV"):
            _prepare(ctx, f"csv-{tag}", lambda s: export_csv(s, user_id=ctx.user_id, client_id=ctx.client_id, month=month))
        _offer(f"csv-{tag}", "Invoice CSV")
        if st.button("Prepare line-item CSV"):
            _prepare(ctx, f"lines-{tag}", lambda s: export_csv(s, user_id=ctx.user_id, client_id=ctx.client_id, month=month, by_line=True))
        _offer(f"lines-{tag}", "Line-item CSV")
    with reg_col:
        st.markdown("**Monthly purchase register**")
        if month is None:
            st.caption("Pick one month to make a register.")
        elif st.button("Prepare purchase register"):
            _prepare(ctx, f"register-{tag}", lambda s: export_register(s, user_id=ctx.user_id, client_id=ctx.client_id, month=month))
        _offer(f"register-{tag}", "Purchase register")
    with tally_col:
        st.markdown("**Tally purchase vouchers (XML)**")
        with st.expander("Tally company and ledger names"):
            company = st.text_input("Company name in Tally", ctx.client_name)
            names = {k: st.text_input(label, getattr(TallyLedgers(), k)) for k, label in
                     [("purchase", "Purchase ledger"), ("cgst", "Input CGST ledger"), ("sgst", "Input SGST ledger"),
                      ("igst", "Input IGST ledger"), ("cess", "Input Cess ledger"), ("round_off", "Round-off ledger")]}
        if st.button("Prepare Tally XML"):
            _prepare(ctx, f"tally-{tag}", lambda s: export_tally(
                s, user_id=ctx.user_id, client_id=ctx.client_id, month=month, company_name=company,
                ledgers=TallyLedgers(**names)))
        _offer(f"tally-{tag}", "Tally vouchers")
        st.caption("Import into a test company in Tally first. The supplier and tax ledgers must already exist there.")

"""Role-based client visibility and review screen tests in Streamlit AppTest."""

from decimal import Decimal as D

import pymupdf
from streamlit.testing.v1 import AppTest

from app.services import admin as admin_svc
from app.services import auth
from app.services.ingest import ingest_file
from app.storage import repositories as repo
from app.storage.db import session_scope
from tests.domain.rules.helpers import CLIENT_GSTIN, TODAY, valid_invoice


def _client_list_harness(db_url, user_id):
    import streamlit as st
    from app.storage.db import make_engine, session_scope
    from app.storage import repositories as repo

    engine = make_engine(db_url)
    with session_scope(engine) as s:
        user = repo.get_user(s, user_id)
        clients = [(c.client_id, c.client_name) for c in repo.list_clients_for_user(s, user_id)]
    st.write(f"ROLE:{user.role}")
    if clients:
        st.sidebar.selectbox("Client", [c[0] for c in clients], format_func=dict(clients).get)
    else:
        st.info("No clients assigned")


def test_staff_sees_only_assigned_clients_while_admin_sees_all(engine):
    with session_scope(engine) as s:
        adm = auth.create_user(s, "admin@firm.in", "admin-pass-123", role="admin")
        staff = auth.create_user(s, "staff@firm.in", "staff-pass-123", role="staff")
        c1 = admin_svc.create_client(s, admin_user_id=adm.user_id, name="Assigned Co", gstin=CLIENT_GSTIN)
        admin_svc.create_client(s, admin_user_id=adm.user_id, name="Unassigned Co", gstin="33ABIPI7732E1ZV")
        admin_svc.assign_client(s, admin_user_id=adm.user_id, target_user_id=staff.user_id, client_id=c1.client_id)

    at_staff = AppTest.from_function(
        _client_list_harness, args=(str(engine.url), staff.user_id), default_timeout=30
    ).run()
    assert at_staff.sidebar.selectbox[0].options == ["Assigned Co"]

    at_admin = AppTest.from_function(
        _client_list_harness, args=(str(engine.url), adm.user_id), default_timeout=30
    ).run()
    assert at_admin.sidebar.selectbox[0].options == ["Assigned Co", "Unassigned Co"]


def test_review_screen_shows_auto_corrected_calculation_notice(engine, tmp_path):
    with session_scope(engine) as s:
        adm = auth.create_user(s, "admin@firm.in", "admin-pass-123", role="admin")
        c1 = admin_svc.create_client(s, admin_user_id=adm.user_id, name="Test Co", gstin=CLIENT_GSTIN)
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Invoice")
        pdf = doc.tobytes()

        base = valid_invoice()
        bad = valid_invoice(
            taxable_total=D("35500"),
            invoice_total=D("41800"),
            items=[base.items[0].model_copy(update={"taxable_value": D("30500")}), base.items[1]],
        )
        txt = f"{bad.supplier_gstin} {bad.buyer_gstin} {bad.invoice_number} 35000.00 41300.00"
        ingest_file(
            s, client_id=c1.client_id, user_id=adm.user_id, file_name="calc_err.pdf",
            data=pdf, upload_dir=tmp_path / "up", financial_year="2026-27",
            reader=lambda d, n: (txt, "pdf_text", []), extractor=lambda _t: bad, today=TODAY,
        )

    def _open_review(db_url, uid, cid, up_dir):
        from pathlib import Path
        from app.storage.db import make_engine
        from app.web.pages import review
        from app.web.session import Ctx
        review.render(Ctx(make_engine(db_url), uid, "admin@firm.in", cid, "Test Co", Path(up_dir), 10, Path("x"), "admin"))

    at = AppTest.from_function(
        _open_review, args=(str(engine.url), adm.user_id, c1.client_id, str(tmp_path / "up")), default_timeout=30
    ).run()
    assert not at.exception
    assert any("Auto-corrected" in i.value for i in at.info)
    assert any("CALCULATION_CORRECTED" in w.value for w in at.warning)


def test_review_screen_allows_human_to_confirm_error_is_correct_and_approve(engine, tmp_path):
    with session_scope(engine) as s:
        adm = auth.create_user(s, "admin@firm.in", "admin-pass-123", role="admin")
        c1 = admin_svc.create_client(s, admin_user_id=adm.user_id, name="Test Co", gstin=CLIENT_GSTIN)
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Invoice")
        pdf = doc.tobytes()

        bad = valid_invoice(taxable_total=D("36000"), invoice_total=D("42300"))
        txt = f"{bad.supplier_gstin} {bad.buyer_gstin} {bad.invoice_number} 36000.00 42300.00"
        ingest_file(
            s, client_id=c1.client_id, user_id=adm.user_id, file_name="taxable_err.pdf",
            data=pdf, upload_dir=tmp_path / "up", financial_year="2026-27",
            reader=lambda d, n: (txt, "pdf_text", []), extractor=lambda _t: bad, today=TODAY,
        )

    def _open_review(db_url, uid, cid, up_dir):
        from pathlib import Path
        from app.storage.db import make_engine
        from app.web.pages import review
        from app.web.session import Ctx
        review.render(Ctx(make_engine(db_url), uid, "admin@firm.in", cid, "Test Co", Path(up_dir), 10, Path("x"), "admin"))

    at = AppTest.from_function(
        _open_review, args=(str(engine.url), adm.user_id, c1.client_id, str(tmp_path / "up")), default_timeout=30
    ).run()
    assert not at.exception
    assert any("TAXABLE_TOTAL_MISMATCH" in e.value for e in at.error)
    assert next(b for b in at.button if b.label == "Approve invoice").disabled

    at = next(b for b in at.button if b.label == "Yes, this is correct (remove error)").click().run()
    assert not at.exception
    assert not any("TAXABLE_TOTAL_MISMATCH" in e.value for e in at.error)
    approve_btn = next(b for b in at.button if b.label == "Approve invoice")
    assert not approve_btn.disabled
    at = approve_btn.click().run()
    assert not at.exception
    with session_scope(engine) as s:
        docs = repo.list_documents(s, c1.client_id, user_id=adm.user_id)
        assert docs[0]["status"] == "approved"


def test_invoices_by_client_page_sorts_by_client_and_respects_isolation(engine, tmp_path):
    with session_scope(engine) as s:
        adm = auth.create_user(s, "admin@firm.in", "admin-pass-123", role="admin")
        staff = auth.create_user(s, "staff@firm.in", "staff-pass-123", role="staff")
        c_zeta = admin_svc.create_client(s, admin_user_id=adm.user_id, name="Zeta Traders", gstin=CLIENT_GSTIN)
        c_alpha = admin_svc.create_client(s, admin_user_id=adm.user_id, name="Alpha Goods", gstin="33ABIPI7732E1ZV")
        admin_svc.assign_client(s, admin_user_id=adm.user_id, target_user_id=staff.user_id, client_id=c_zeta.client_id)

        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Invoice")
        pdf = doc.tobytes()

        from app.domain.gstin import make_gstin
        inv_z = valid_invoice(invoice_number="Z-100")
        inv_a = valid_invoice(
            invoice_number="A-100",
            supplier_gstin=make_gstin("33", "DTNFM5663X"),
            buyer_gstin="33ABIPI7732E1ZV",
            place_of_supply="Tamil Nadu (33)",
        )
        for cid, inv, fname in ((c_zeta.client_id, inv_z, "z.pdf"), (c_alpha.client_id, inv_a, "a.pdf")):
            txt = f"{inv.supplier_gstin} {inv.buyer_gstin} {inv.invoice_number} {inv.taxable_total} {inv.invoice_total}"
            ingest_file(
                s, client_id=cid, user_id=adm.user_id, file_name=fname, data=pdf,
                upload_dir=tmp_path / "up", financial_year="2026-27",
                reader=lambda d, n, t=txt: (t, "pdf_text", []), extractor=lambda _t, f=inv: f, today=TODAY,
            )

    def _open_invoices(db_url, uid):
        from app.storage.db import make_engine
        from app.web.pages import invoices
        invoices.render(make_engine(db_url), uid)

    at_staff = AppTest.from_function(_open_invoices, args=(str(engine.url), staff.user_id), default_timeout=30).run()
    assert not at_staff.exception
    df_staff = at_staff.dataframe[0].value
    assert list(df_staff["Client"]) == ["Zeta Traders"]
    assert any("Open invoice: Zeta Traders — z.pdf" in s.value for s in at_staff.subheader)
    assert len(at_staff.get("image")) >= 1

    at_admin = AppTest.from_function(_open_invoices, args=(str(engine.url), adm.user_id), default_timeout=30).run()
    assert not at_admin.exception
    df_admin = at_admin.dataframe[0].value
    assert list(df_admin["Client"]) == ["Alpha Goods", "Zeta Traders"]
    assert any("Open invoice: Alpha Goods — a.pdf" in s.value for s in at_admin.subheader)

    # Admin can click "Open" on Zeta Traders' invoice (document_id=1) directly inside the app without downloading
    zeta_btn = next(b for b in at_admin.button if b.key == "open-inv-1")
    at_admin = zeta_btn.click().run()
    assert not at_admin.exception
    assert any("Open invoice: Zeta Traders — z.pdf" in s.value for s in at_admin.subheader)
    assert len(at_admin.get("image")) >= 1

"""Per-client isolation tests: staff cannot reach another client's documents, invoices, files,
exports, or audit history; admins can manage assignments and view global audit logs.
"""

from decimal import Decimal as D

import pymupdf
import pytest

from app.domain.gstin import make_gstin
from app.services import admin as admin_svc
from app.services import auth
from app.services.edit import apply_edits
from app.services.export import export_csv, export_register, export_tally, preview_register
from app.services.ingest import get_document_file, ingest_file, retry_document
from app.services.review import accept_warning, approve_invoice, reject_document
from app.storage import repositories as repo
from app.storage.db import session_scope

from .helpers import CLIENT_GSTIN, TODAY, valid_invoice


def _pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Sample")
    return doc.tobytes()


@pytest.fixture
def isolated_world(engine, tmp_path):
    """Admin + two staff members (staff_a -> client_a, staff_b -> client_b) with real ingested data."""
    with session_scope(engine) as s:
        admin = auth.create_user(s, "admin@firm.in", "admin-password-123", role="admin")
        staff_a = auth.create_user(s, "a@firm.in", "staff-a-password-123", role="staff")
        staff_b = auth.create_user(s, "b@firm.in", "staff-b-password-123", role="staff")
        client_a = admin_svc.create_client(s, admin_user_id=admin.user_id, name="Client A", gstin=CLIENT_GSTIN)
        client_b = admin_svc.create_client(s, admin_user_id=admin.user_id, name="Client B", gstin="33ABIPI7732E1ZV")
        admin_svc.assign_client(s, admin_user_id=admin.user_id, target_user_id=staff_a.user_id, client_id=client_a.client_id)
        admin_svc.assign_client(s, admin_user_id=admin.user_id, target_user_id=staff_b.user_id, client_id=client_b.client_id)

        pdf = _pdf_bytes()
        tn_supplier = make_gstin("33", "DTNFM5663X")
        clean_b = valid_invoice(
            supplier_gstin=tn_supplier,
            buyer_gstin="33ABIPI7732E1ZV",
            place_of_supply="Tamil Nadu (33)",
        )
        warn_b = valid_invoice(
            invoice_number="WARN-B",
            supplier_gstin=tn_supplier,
            buyer_gstin="33ABIPI7732E1ZV",
            place_of_supply="Tamil Nadu (33)",
            round_off=D(2),
            invoice_total=D(41302),
        )

        def _reader(fields):
            text = f"{fields.supplier_gstin} {fields.buyer_gstin} {fields.invoice_number} {fields.taxable_total} {fields.invoice_total}"
            return lambda d, n: (text, "pdf_text", [])

        res_clean = ingest_file(
            s, client_id=client_b.client_id, user_id=staff_b.user_id, file_name="b_clean.pdf",
            data=pdf, upload_dir=tmp_path / "up", financial_year="2026-27",
            reader=_reader(clean_b), extractor=lambda _t: clean_b, today=TODAY,
        )
        res_warn = ingest_file(
            s, client_id=client_b.client_id, user_id=staff_b.user_id, file_name="b_warn.pdf",
            data=pdf, upload_dir=tmp_path / "up", financial_year="2026-27",
            reader=_reader(warn_b), extractor=lambda _t: warn_b, today=TODAY,
        )
        inv_b = repo.get_document(s, client_b.client_id, res_warn.document_id, user_id=staff_b.user_id).invoice
        val_b = repo.open_validations(s, client_b.client_id, inv_b.invoice_id, user_id=staff_b.user_id)[0]

    return {
        "engine": engine,
        "tmp_path": tmp_path,
        "admin": admin.user_id,
        "staff_a": staff_a.user_id,
        "staff_b": staff_b.user_id,
        "client_a": client_a.client_id,
        "client_b": client_b.client_id,
        "doc_b_clean": res_clean.document_id,
        "doc_b_warn": res_warn.document_id,
        "inv_b_warn": inv_b.invoice_id,
        "val_b_warn": val_b.validation_id,
    }


def test_staff_sees_only_assigned_clients(isolated_world):
    w = isolated_world
    with session_scope(w["engine"]) as s:
        assert [c.client_id for c in repo.list_clients_for_user(s, w["staff_a"])] == [w["client_a"]]
        assert [c.client_id for c in repo.list_clients_for_user(s, w["staff_b"])] == [w["client_b"]]
        assert {c.client_id for c in repo.list_clients_for_user(s, w["admin"])} == {w["client_a"], w["client_b"]}


def test_staff_cannot_reach_another_clients_documents_and_invoices(isolated_world):
    w = isolated_world
    with session_scope(w["engine"]) as s:
        for fn in (
            lambda: repo.status_counts(s, w["client_b"], user_id=w["staff_a"]),
            lambda: repo.list_documents(s, w["client_b"], user_id=w["staff_a"]),
            lambda: repo.get_document(s, w["client_b"], w["doc_b_warn"], user_id=w["staff_a"]),
            lambda: repo.get_invoice(s, w["client_b"], w["inv_b_warn"], user_id=w["staff_a"]),
            lambda: repo.finding_counts(s, w["client_b"], user_id=w["staff_a"]),
            lambda: apply_edits(s, user_id=w["staff_a"], client_id=w["client_b"],
                                invoice_id=w["inv_b_warn"], header={"supplier_name": "Hack"}),
            lambda: accept_warning(s, user_id=w["staff_a"], client_id=w["client_b"], validation_id=w["val_b_warn"]),
            lambda: approve_invoice(s, user_id=w["staff_a"], client_id=w["client_b"], invoice_id=w["inv_b_warn"]),
            lambda: reject_document(s, user_id=w["staff_a"], client_id=w["client_b"],
                                    document_id=w["doc_b_warn"], reason="hack"),
            lambda: retry_document(s, user_id=w["staff_a"], client_id=w["client_b"], document_id=w["doc_b_warn"]),
        ):
            with pytest.raises(repo.AccessDeniedError):
                fn()


def test_staff_cannot_reach_another_clients_files(isolated_world):
    w = isolated_world
    with session_scope(w["engine"]) as s:
        with pytest.raises(repo.AccessDeniedError):
            get_document_file(
                s, user_id=w["staff_a"], client_id=w["client_b"],
                document_id=w["doc_b_clean"], upload_dir=w["tmp_path"] / "up",
            )
        # Assigned staff CAN read their own client's file
        name, ftype, data = get_document_file(
            s, user_id=w["staff_b"], client_id=w["client_b"],
            document_id=w["doc_b_clean"], upload_dir=w["tmp_path"] / "up",
        )
        assert name == "b_clean.pdf" and ftype == "pdf" and data.startswith(b"%PDF-")


def test_staff_cannot_reach_another_clients_exports(isolated_world):
    w = isolated_world
    with session_scope(w["engine"]) as s:
        for fn in (
            lambda: preview_register(s, w["client_b"], "2026-04", user_id=w["staff_a"]),
            lambda: export_csv(s, user_id=w["staff_a"], client_id=w["client_b"]),
            lambda: export_register(s, user_id=w["staff_a"], client_id=w["client_b"], month="2026-04"),
            lambda: export_tally(s, user_id=w["staff_a"], client_id=w["client_b"]),
        ):
            with pytest.raises(repo.AccessDeniedError):
                fn()


def test_staff_cannot_reach_another_clients_or_global_audit_history(isolated_world):
    w = isolated_world
    with session_scope(w["engine"]) as s:
        for fn in (
            lambda: repo.audit_for_invoice(s, w["client_b"], w["inv_b_warn"], user_id=w["staff_a"]),
            lambda: repo.recent_activity(s, w["client_b"], user_id=w["staff_a"]),
            lambda: admin_svc.audit_log(s, admin_user_id=w["staff_a"]),
            lambda: admin_svc.list_users(s, admin_user_id=w["staff_a"]),
            lambda: admin_svc.assign_client(
                s, admin_user_id=w["staff_a"], target_user_id=w["staff_a"], client_id=w["client_b"]
            ),
        ):
            with pytest.raises(repo.AccessDeniedError):
                fn()
        # Admin CAN view global audit log and access client B
        assert len(admin_svc.audit_log(s, admin_user_id=w["admin"])) >= 1
        assert repo.status_counts(s, w["client_b"], user_id=w["admin"])["approved"] == 1


def test_list_invoices_by_client_is_sorted_and_isolated(isolated_world):
    w = isolated_world
    with session_scope(w["engine"]) as s:
        # Staff A has only Client A (no invoices); must never see Client B's invoices
        assert repo.list_invoices_by_client(s, w["staff_a"]) == []

        # Staff B sees only Client B's 2 invoices
        staff_b_rows = repo.list_invoices_by_client(s, w["staff_b"])
        assert len(staff_b_rows) == 2
        assert {r["client_id"] for r in staff_b_rows} == {w["client_b"]}

        # Add an invoice to Client A and verify Admin sees all sorted by client_name
        clean_a = valid_invoice(invoice_number="A-001")
        doc_a = repo.system_create_document(
            s, client_id=w["client_a"], financial_year="2026-27", file_name="a.pdf",
            file_type="pdf", file_path="/tmp/a.pdf", file_size=100, uploaded_by=w["admin"],
        )
        from app.services.process import process_invoice
        process_invoice(s, client_id=w["client_a"], document_id=doc_a.document_id, fields=clean_a, today=TODAY)

        admin_rows = repo.list_invoices_by_client(s, w["admin"])
        assert [r["client_name"] for r in admin_rows] == ["Client A", "Client B", "Client B"]

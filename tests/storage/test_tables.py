from decimal import Decimal as D

import pytest
from sqlalchemy.exc import IntegrityError

from app.storage.db import session_scope
from app.storage.tables import Client, Document, Invoice, User


def _user(session):
    user = User(email="a@example.com", password_hash="!")
    session.add(user)
    session.flush()
    return user.user_id


def test_money_comes_back_exactly(engine):
    with session_scope(engine) as s:
        client = Client(client_name="K", gstin="27AKLPK4521M1ZU", state_code="27")
        s.add(client)
        s.flush()
        doc = Document(client_id=client.client_id, financial_year="2026-27", file_name="a.pdf",
                       file_type="pdf", file_path="/x", uploaded_by=_user(s))
        s.add(doc)
        s.flush()
        s.add(Invoice(client_id=client.client_id, document_id=doc.document_id, financial_year="2026-27",
                      invoice_total=D("41300.00"), round_off=D("-0.01"), taxable_total=D("0.30")))
    with session_scope(engine) as s:
        invoice = s.query(Invoice).one()
        assert (invoice.invoice_total, invoice.round_off, invoice.taxable_total) == (D("41300.00"), D("-0.01"), D("0.30"))
        assert isinstance(invoice.invoice_total, D) and invoice.cgst_total is None


def test_a_document_cannot_point_to_a_missing_client(engine):
    with pytest.raises(IntegrityError):
        with session_scope(engine) as s:
            s.add(Document(client_id=999, financial_year="2026-27", file_name="a.pdf", file_type="pdf",
                           file_path="/x", uploaded_by=_user(s)))


def test_a_failed_unit_of_work_saves_nothing(engine):
    with pytest.raises(RuntimeError):
        with session_scope(engine) as s:
            s.add(Client(client_name="K", gstin="27AKLPK4521M1ZU", state_code="27"))
            s.flush()
            raise RuntimeError("boom")
    with session_scope(engine) as s:
        assert s.query(Client).count() == 0

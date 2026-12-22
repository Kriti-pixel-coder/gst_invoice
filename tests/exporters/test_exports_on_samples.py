"""Export all approved sample invoices from a real database and check the files."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from lxml import etree
from sqlalchemy import select

from app.exporters.tally_xml import validate_tally_xml
from app.services.export import export_csv, export_register, export_tally
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import Document, User
from tools.demo_inbox import load_samples

SAMPLES = Path(__file__).resolve().parents[2] / "data" / "samples"
pytestmark = pytest.mark.skipif(not (SAMPLES / "answer_keys").exists(), reason="generate the samples first")


@pytest.fixture
def loaded(engine):
    load_samples(engine, SAMPLES, today=date(2026, 12, 14))
    with session_scope(engine) as s:
        user_obj = s.scalar(select(User))
        clients = [c.client_id for c in repo.list_all_clients(s)]
        for cid in clients:
            repo.assign_client(s, user_obj.user_id, cid)
        user = user_obj.user_id
    return engine, user, clients


def test_every_approved_sample_exports_to_valid_balanced_tally_xml(loaded):
    engine, user, clients = loaded
    total_vouchers = 0
    for client in clients:
        with session_scope(engine) as s:
            approved = len(repo.approved_invoices(s, client, user_id=user))
            out = export_tally(s, user_id=user, client_id=client)
        validate_tally_xml(out.data)
        vouchers = etree.fromstring(out.data).findall(".//VOUCHER")
        assert len(vouchers) == out.count == approved and not out.skipped
        assert all(sum(D(a.text) for a in v.iter("AMOUNT")) == 0 for v in vouchers)
        total_vouchers += len(vouchers)
    assert total_vouchers == 106


def test_register_and_csv_agree_with_the_invoices_for_every_month(loaded):
    engine, user, clients = loaded
    for client in clients:
        with session_scope(engine) as s:
            months = repo.approved_months(s, client, user_id=user)
            for month in months:
                invoices = repo.approved_invoices(s, client, month, user_id=user)
                reg = export_register(s, user_id=user, client_id=client, month=month)
                assert reg.count == len(invoices)
                last = reg.data.decode("utf-8-sig").strip().splitlines()[-1].split(",")
                assert D(last[-1]) == sum(i.invoice_total for i in invoices)
                assert D(last[6]) == sum(i.taxable_total for i in invoices)
    assert len(months) >= 1


def test_only_clean_invoices_are_in_the_exports(loaded):
    engine, user, clients = loaded
    with session_scope(engine) as s:
        names = {d.file_name for d in s.scalars(select(Document).where(Document.status != "approved"))}
        exported = set()
        for client in clients:
            exported |= {i.document.file_name for i in repo.approved_invoices(s, client, user_id=user)}
    assert len(names) == 44 and not names & exported and len(exported) == 106

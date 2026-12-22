"""Run each page in Streamlit's test runner against a database loaded with the 150 samples."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import AuditLog, Document, Invoice, User
from tools.demo_inbox import load_samples

SAMPLES = Path(__file__).resolve().parents[2] / "data" / "samples"
pytestmark = pytest.mark.skipif(not (SAMPLES / "answer_keys").exists(), reason="generate the samples first")


def _page(page, db_url, client_id, user_id, upload_dir):
    """The script AppTest runs: build the context the real app builds, then draw one page."""
    import importlib
    from pathlib import Path
    from app.storage.db import make_engine
    from app.web.session import Ctx
    engine = make_engine(db_url)
    module = importlib.import_module(f"app.web.pages.{page}")
    module.render(Ctx(engine, user_id, "staff@demo.local", client_id, "Test client", Path(upload_dir), 10, Path("x")))


@pytest.fixture
def world(engine, tmp_path):
    load_samples(engine, SAMPLES, today=date(2026, 12, 14))
    with session_scope(engine) as s:
        user = s.scalar(select(User)).user_id
        clients = {c.client_name: c.client_id for c in repo.list_all_clients(s)}
        for cid in clients.values():
            repo.assign_client(s, user, cid)
    url = str(engine.url)

    def open_page(page, client="Kulkarni Traders"):
        return AppTest.from_function(_page, args=(page, url, clients[client], user, str(tmp_path / "up")),
                                     default_timeout=60).run()
    return engine, clients, user, open_page


def test_dashboard_shows_counts_findings_and_health(world):
    engine, clients, user, open_page = world
    at = open_page("dashboard")
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    with session_scope(engine) as s:
        expected = repo.status_counts(s, clients["Kulkarni Traders"], user_id=user)
    assert metrics["Approved"] == str(expected["approved"]) and metrics["Needs review"] == str(expected["needs_review"])
    assert any("Database" in x.value for x in at.success)           # health check line


def test_review_shows_the_findings_and_a_fix_can_be_saved_and_approved(world):
    engine, clients, user, open_page = world
    client = clients["Kulkarni Traders"]
    with session_scope(engine) as s:   # a needs-review invoice whose only problem is a wrong total
        rows = repo.list_documents(s, client, ["needs_review"], user_id=user)
        target = next(r for r in rows if _rules(engine, r["invoice_id"]) == {"TOTAL_MISMATCH"})
    key = json.loads((SAMPLES / "answer_keys" / f"{target['file_name'].rsplit('.', 1)[0]}.json").read_text())
    f = key["fields"]   # the key holds what is PRINTED, wrong total included; the right one is the sum of the parts
    right_total = format(sum(Decimal(f[n]) for n in ("taxable_total", "cgst_total", "sgst_total", "igst_total",
                                                     "cess_total", "round_off")), "f")
    assert right_total != f["invoice_total"]

    at = open_page("review")
    assert not at.exception
    at.selectbox[0].set_value(target["document_id"]).run()
    assert any("TOTAL_MISMATCH" in e.value for e in at.error)       # the rule is explained on screen
    assert next(b for b in at.button if b.label == "Approve invoice").disabled   # blocked while an error is open

    box = next(t for t in at.text_input if t.key.startswith("invoice_total-"))
    wrong = box.value
    box.set_value(right_total)                                       # a person types the right amount...
    next(b for b in at.button if b.label == "Save changes").click().run()   # ...and presses Save
    assert not at.exception

    with session_scope(engine) as s:
        edits = [(a.field_name, a.old_value, a.new_value, a.user_id) for a in s.scalars(select(AuditLog).where(AuditLog.action == "edit"))]
    assert edits == [("invoice_total", wrong, right_total, user)]
    assert _rules(engine, target["invoice_id"]) == set()

    at.selectbox[0].set_value(target["document_id"]).run()
    approve = next(b for b in at.button if b.label == "Approve invoice")
    assert not approve.disabled
    approve.click().run()
    with session_scope(engine) as s:
        assert repo.get_document(s, client, target["document_id"], user_id=user).status == "approved"


def test_a_wrong_value_is_refused_with_a_plain_message_and_nothing_changes(world):
    engine, clients, user, open_page = world
    at = open_page("review")
    box = next(t for t in at.text_input if t.key.startswith("invoice_total-"))
    box.set_value("lots")
    next(b for b in at.button if b.label == "Save changes").click().run()
    assert any("Nothing was saved" in e.value for e in at.error)
    with session_scope(engine) as s:
        assert s.query(AuditLog).filter(AuditLog.action == "edit").count() == 0


def test_a_duplicate_can_be_rejected_with_a_reason(world):
    engine, clients, user, open_page = world
    client = next(c for c in clients.values() if _dup_docs(engine, c))
    target = _dup_docs(engine, client)[0]
    at = open_page("review", client=_name(clients, client))
    at.selectbox[0].set_value(target).run()
    reason = next(t for t in at.text_input if t.key == f"why-{target}")
    reason.set_value("duplicate").run()
    next(b for b in at.button if b.label == "Reject document").click().run()
    with session_scope(engine) as s:
        assert repo.get_document(s, client, target, user_id=user).status == "rejected"


def test_exports_page_prepares_valid_files(world):
    engine, clients, user, open_page = world
    at = open_page("exports")
    assert not at.exception
    assert [m.label for m in at.metric] == ["Invoices", "Taxable value", "Tax", "Invoice total"]
    for label, prefix in [("Prepare invoice CSV", "csv-"), ("Prepare Tally XML", "tally-")]:
        next(b for b in at.button if b.label == label).click().run()
        assert not at.exception
        assert any(k.startswith(prefix) for k in list(at.session_state))
    with session_scope(engine) as s:
        actions = [a.field_name for a in s.scalars(select(AuditLog).where(AuditLog.action == "export"))]
    assert actions == ["csv", "tally_xml"]


def test_upload_page_explains_when_the_ai_is_not_configured(world, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GROQ_MODEL", "")
    monkeypatch.setenv("FALL_BACK_GROQ_API_KEY", "")
    monkeypatch.setenv("FALL_BACK_GROQ_MODEL", "")
    engine, clients, user, open_page = world
    at = open_page("upload")
    assert any("needs the AI service" in e.value for e in at.error)


# helpers --------------------------------------------------------------------------------------
def _rules(engine, invoice_id):
    from app.storage.tables import Validation
    with session_scope(engine) as s:
        return {v.rule_id for v in s.scalars(select(Validation).where(Validation.invoice_id == invoice_id, Validation.resolved.is_(False)))}


def _dup_docs(engine, client):
    from app.storage.tables import Validation
    with session_scope(engine) as s:
        return [d for (d,) in s.execute(
            select(Document.document_id).join(Invoice, Invoice.document_id == Document.document_id)
            .join(Validation, Validation.invoice_id == Invoice.invoice_id)
            .where(Document.client_id == client, Validation.rule_id == "DUPLICATE_INVOICE"))]


def _name(clients, client_id):
    return next(n for n, i in clients.items() if i == client_id)

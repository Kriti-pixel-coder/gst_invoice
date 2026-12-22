"""Small builders so each service test reads as one short story."""

from tests.domain.rules.helpers import CLIENT_GSTIN, TODAY, line, valid_invoice  # noqa: F401

from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import User


def add_user(engine, email="staff@example.com", role="staff") -> int:
    with session_scope(engine) as s:
        user = User(email=email, role=role, password_hash="!", is_active=True)
        s.add(user)
        s.flush()
        return user.user_id


def add_client(engine, name="Kulkarni Traders", gstin=CLIENT_GSTIN, assign_to: int | None = None) -> int:
    with session_scope(engine) as s:
        cid = repo.get_or_create_client(s, name, gstin).client_id
        if assign_to is not None:
            repo.assign_client(s, assign_to, cid)
        return cid


def assign(engine, user_id: int, client_id: int) -> None:
    with session_scope(engine) as s:
        repo.assign_client(s, user_id, client_id)


def add_document(session, client_id, user_id, name="a.pdf", fy="2026-27") -> int:
    return repo.system_create_document(
        session, client_id=client_id, financial_year=fy, file_name=name,
        file_type="pdf", file_path=f"/data/{name}", file_size=1000,
        uploaded_by=user_id,
    ).document_id


def process_one(engine, fields, client_id=None, user_id=None, name="a.pdf", **kw):
    """Create a document, process it and commit. Returns (user_id, client_id, document_id, ProcessResult)."""
    from app.services.process import process_invoice
    user_id = user_id or add_user(engine, f"{name}@example.com")
    client_id = client_id or add_client(engine)
    assign(engine, user_id, client_id)
    with session_scope(engine) as s:
        doc_id = add_document(s, client_id, user_id, name)
        result = process_invoice(s, client_id=client_id, document_id=doc_id, fields=fields, today=TODAY, **kw)
    return user_id, client_id, doc_id, result


def approved_invoice(engine, fields=None, client_id=None, user_id=None, name="a.pdf"):
    """Process a valid invoice (auto-approved) and return (user, client, invoice id)."""
    user, client, _, result = process_one(engine, fields or valid_invoice(), client_id, user_id, name)
    return user, client, result.invoice_id

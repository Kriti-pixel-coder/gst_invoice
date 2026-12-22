"""All reading and writing of the database lives here. Nothing else writes SQL.

Per-client isolation is enforced in ONE shared place (`authorize_client` / `for_client`):
- Admins may access any existing client.
- Staff may access only clients explicitly assigned to them in `assignments`.
- All user-facing client queries and file reads require `user_id` and go through `ClientScope`.
"""

import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.domain import status as doc_status
from app.logging_config import log_event

from .tables import Assignment, AuditLog, Client, Document, Invoice, Item, User, Validation

log = logging.getLogger(__name__)

INVOICE_FIELDS = (
    "supplier_name", "supplier_gstin", "buyer_name", "buyer_gstin", "invoice_number",
    "invoice_date", "place_of_supply", "reverse_charge", "taxable_total", "cgst_total",
    "sgst_total", "igst_total", "cess_total", "round_off", "invoice_total",
)
ITEM_FIELDS = (
    "description", "hsn_sac", "quantity", "unit", "rate", "discount", "taxable_value",
    "tax_rate_percent", "cgst", "sgst", "igst",
)


class NotFoundError(LookupError):
    """The record does not exist, or belongs to another client."""


class AccessDeniedError(NotFoundError):
    """The user is not allowed to access this client or admin resource."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- authorization (the ONE shared enforcement point) ----------------------------------------
def _active_user(session: Session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None or not user.is_active:
        log_event(log, "access.denied", level=logging.WARNING, user_id=user_id, reason="inactive_or_missing")
        raise AccessDeniedError(f"user {user_id}")
    return user


def require_admin(session: Session, user_id: int) -> User:
    """Verify `user_id` is an active administrator."""
    user = _active_user(session, user_id)
    if user.role != "admin":
        log_event(log, "access.denied", level=logging.WARNING, user_id=user_id, reason="admin_required")
        raise AccessDeniedError("Administrator access required.")
    return user


def authorize_client(session: Session, user_id: int, client_id: int) -> Client:
    """The single shared server-side check for per-client isolation.

    Active admins can access any existing client; active staff can access only clients
    present in `assignments`. Raises AccessDeniedError (subclass of NotFoundError) on denial.
    """
    user = _active_user(session, user_id)
    if user.role != "admin":
        assigned = session.get(Assignment, (user_id, client_id))
        if assigned is None:
            log_event(log, "access.denied", level=logging.WARNING, user_id=user_id, client_id=client_id)
            raise AccessDeniedError(f"client {client_id}")
    return system_get_client(session, client_id)


def list_clients_for_user(session: Session, user_id: int) -> list[Client]:
    """Clients visible to this user: all for admin, assigned-only for staff."""
    user = _active_user(session, user_id)
    if user.role == "admin":
        return list(session.scalars(select(Client).order_by(Client.client_name)))
    return list(session.scalars(
        select(Client)
        .join(Assignment, Assignment.client_id == Client.client_id)
        .where(Assignment.user_id == user_id)
        .order_by(Client.client_name)
    ))


def list_invoices_by_client(session: Session, user_id: int, statuses=None) -> list[dict]:
    """All visible documents/invoices sorted by client name, respecting per-client isolation."""
    visible_clients = list_clients_for_user(session, user_id)
    if not visible_clients:
        return []
    client_ids = [c.client_id for c in visible_clients]

    query = (
        select(Document, Client, Invoice)
        .join(Client, Client.client_id == Document.client_id)
        .join(Invoice, Invoice.document_id == Document.document_id, isouter=True)
        .where(Document.client_id.in_(client_ids))
        .order_by(
            func.lower(Client.client_name),
            Client.client_id,
            Invoice.invoice_date.desc(),
            Document.document_id.desc(),
        )
    )
    if statuses:
        query = query.where(Document.status.in_(statuses))
    rows_raw = session.execute(query).all()

    counts: dict[int, dict[str, int]] = {}
    for invoice_id, severity, n in session.execute(
        select(Validation.invoice_id, Validation.severity, func.count())
        .join(Invoice, Invoice.invoice_id == Validation.invoice_id)
        .where(Invoice.client_id.in_(client_ids), Validation.resolved.is_(False))
        .group_by(Validation.invoice_id, Validation.severity)
    ):
        counts.setdefault(invoice_id, {})[severity] = n

    out = []
    for doc, client, inv in rows_raw:
        open_counts = counts.get(inv.invoice_id, {}) if inv else {}
        out.append({
            "client_id": client.client_id,
            "client_name": client.client_name,
            "client_gstin": client.gstin,
            "document_id": doc.document_id,
            "invoice_id": inv.invoice_id if inv else None,
            "file_name": doc.file_name,
            "financial_year": doc.financial_year,
            "status": doc.status,
            "failure_reason": doc.failure_reason,
            "uploaded_at": doc.uploaded_at,
            "supplier_name": inv.supplier_name if inv else None,
            "invoice_number": inv.invoice_number if inv else None,
            "invoice_date": inv.invoice_date if inv else None,
            "invoice_total": inv.invoice_total if inv else None,
            "open_errors": open_counts.get("error", 0),
            "open_warnings": open_counts.get("warning", 0),
        })
    return out


class ClientScope:
    """Authorized view over one client's data. Obtained only via `for_client`."""

    def __init__(self, session: Session, user_id: int, client: Client):
        self.session = session
        self.user_id = user_id
        self.client = client
        self.client_id = client.client_id

    def create_document(self, *, financial_year: str, file_name: str, file_type: str,
                        file_path: str, file_size: int) -> Document:
        return system_create_document(
            self.session, client_id=self.client_id, financial_year=financial_year,
            file_name=file_name, file_type=file_type, file_path=file_path,
            file_size=file_size, uploaded_by=self.user_id,
        )

    def get_document(self, document_id: int) -> Document:
        return system_get_document(self.session, self.client_id, document_id)

    def read_document_bytes(self, document_id: int, upload_dir: Path | None = None) -> tuple[Document, bytes]:
        doc = self.get_document(document_id)
        path = Path(doc.file_path).resolve()
        if upload_dir is not None:
            root = Path(upload_dir).resolve()
            if not path.is_relative_to(root):
                raise NotFoundError(f"document {document_id}")
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(str(path))
        return doc, path.read_bytes()

    def get_invoice(self, invoice_id: int) -> Invoice:
        return system_get_invoice(self.session, self.client_id, invoice_id)

    def open_validations(self, invoice_id: int) -> list[Validation]:
        self.get_invoice(invoice_id)
        return list(self.session.scalars(
            select(Validation)
            .where(Validation.invoice_id == invoice_id, Validation.resolved.is_(False))
            .order_by(Validation.validation_id)
        ))

    def get_validation(self, validation_id: int) -> Validation:
        row = self.session.scalar(
            select(Validation)
            .join(Invoice, Invoice.invoice_id == Validation.invoice_id)
            .where(Validation.validation_id == validation_id, Invoice.client_id == self.client_id)
        )
        if row is None:
            raise NotFoundError(f"validation {validation_id}")
        return row

    def add_audit(self, *, action: str, invoice_id: int | None = None, field_name: str | None = None,
                  old_value: str | None = None, new_value: str | None = None) -> None:
        add_audit(self.session, user_id=self.user_id, client_id=self.client_id, action=action,
                  invoice_id=invoice_id, field_name=field_name, old_value=old_value, new_value=new_value)

    def status_counts(self) -> dict[str, int]:
        rows = self.session.execute(
            select(Document.status, func.count())
            .where(Document.client_id == self.client_id)
            .group_by(Document.status)
        ).all()
        counts = {s: 0 for s in doc_status.ALL}
        counts.update({s: n for s, n in rows})
        return counts

    def list_documents(self, statuses=None) -> list[dict]:
        """Documents of one client with invoice summary and open finding counts, newest first."""
        query = (select(Document)
                 .where(Document.client_id == self.client_id)
                 .order_by(Document.document_id.desc()))
        if statuses:
            query = query.where(Document.status.in_(statuses))
        docs = list(self.session.scalars(query))
        counts: dict[int, dict[str, int]] = {}
        for invoice_id, severity, n in self.session.execute(
                select(Validation.invoice_id, Validation.severity, func.count())
                .join(Invoice, Invoice.invoice_id == Validation.invoice_id)
                .where(Invoice.client_id == self.client_id, Validation.resolved.is_(False))
                .group_by(Validation.invoice_id, Validation.severity)):
            counts.setdefault(invoice_id, {})[severity] = n
        rows = []
        for doc in docs:
            inv = doc.invoice
            open_counts = counts.get(inv.invoice_id, {}) if inv else {}
            rows.append({
                "document_id": doc.document_id, "invoice_id": inv.invoice_id if inv else None,
                "file_name": doc.file_name, "status": doc.status, "failure_reason": doc.failure_reason,
                "uploaded_at": doc.uploaded_at, "supplier_name": inv.supplier_name if inv else None,
                "invoice_number": inv.invoice_number if inv else None,
                "invoice_total": inv.invoice_total if inv else None,
                "open_errors": open_counts.get("error", 0), "open_warnings": open_counts.get("warning", 0),
            })
        return rows

    def finding_counts(self) -> list[tuple[str, str, int]]:
        """(rule id, severity, how many invoices) for findings that are still open."""
        return [tuple(r) for r in self.session.execute(
            select(Validation.rule_id, Validation.severity, func.count())
            .join(Invoice, Invoice.invoice_id == Validation.invoice_id)
            .where(Invoice.client_id == self.client_id, Validation.resolved.is_(False))
            .group_by(Validation.rule_id, Validation.severity)
            .order_by(func.count().desc(), Validation.rule_id)
        )]

    def audit_for_invoice(self, invoice_id: int) -> list[dict]:
        self.get_invoice(invoice_id)
        rows = self.session.execute(
            select(AuditLog, User.email)
            .join(User, User.user_id == AuditLog.user_id, isouter=True)
            .where(AuditLog.client_id == self.client_id, AuditLog.invoice_id == invoice_id)
            .order_by(AuditLog.audit_id)
        ).all()
        return [{"when": a.created_at, "who": email or "system", "action": a.action, "field": a.field_name,
                 "old": a.old_value, "new": a.new_value} for a, email in rows]

    def recent_activity(self, limit: int = 15) -> list[dict]:
        rows = self.session.execute(
            select(AuditLog, User.email, Invoice.invoice_number)
            .join(User, User.user_id == AuditLog.user_id, isouter=True)
            .join(Invoice, Invoice.invoice_id == AuditLog.invoice_id, isouter=True)
            .where(AuditLog.client_id == self.client_id)
            .order_by(AuditLog.audit_id.desc())
            .limit(limit)
        ).all()
        return [{"when": a.created_at, "who": email or "system", "action": a.action,
                 "invoice": number, "field": a.field_name, "new": a.new_value} for a, email, number in rows]

    def approved_invoices(self, month: str | None = None) -> list[Invoice]:
        """Approved invoices of this client, oldest invoice date first."""
        query = (select(Invoice)
                 .join(Document, Document.document_id == Invoice.document_id)
                 .where(Invoice.client_id == self.client_id, Document.status == doc_status.APPROVED)
                 .order_by(Invoice.invoice_date, Invoice.invoice_number))
        if month:
            query = query.where(Invoice.invoice_date.like(f"{month}-%"))
        return list(self.session.scalars(query))

    def approved_months(self) -> list[str]:
        dates = self.session.scalars(
            select(Invoice.invoice_date)
            .join(Document, Document.document_id == Invoice.document_id)
            .where(Invoice.client_id == self.client_id, Document.status == doc_status.APPROVED)
        )
        return sorted({d[:7] for d in dates if d and len(d) >= 7 and d[4] == "-"})


def for_client(session: Session, user_id: int, client_id: int) -> ClientScope:
    """Authorize `user_id` for `client_id` and return a scoped accessor."""
    return ClientScope(session, user_id, authorize_client(session, user_id, client_id))


# --- user-scoped convenience wrappers (all enforce `for_client`) -----------------------------
def get_document(session: Session, client_id: int, document_id: int, *, user_id: int) -> Document:
    return for_client(session, user_id, client_id).get_document(document_id)


def get_invoice(session: Session, client_id: int, invoice_id: int, *, user_id: int) -> Invoice:
    return for_client(session, user_id, client_id).get_invoice(invoice_id)


def open_validations(session: Session, client_id: int, invoice_id: int, *, user_id: int) -> list[Validation]:
    return for_client(session, user_id, client_id).open_validations(invoice_id)


def get_validation(session: Session, client_id: int, validation_id: int, *, user_id: int) -> Validation:
    return for_client(session, user_id, client_id).get_validation(validation_id)


def status_counts(session: Session, client_id: int, *, user_id: int) -> dict[str, int]:
    return for_client(session, user_id, client_id).status_counts()


def list_documents(session: Session, client_id: int, statuses=None, *, user_id: int) -> list[dict]:
    return for_client(session, user_id, client_id).list_documents(statuses)


def finding_counts(session: Session, client_id: int, *, user_id: int) -> list[tuple[str, str, int]]:
    return for_client(session, user_id, client_id).finding_counts()


def audit_for_invoice(session: Session, client_id: int, invoice_id: int, *, user_id: int) -> list[dict]:
    return for_client(session, user_id, client_id).audit_for_invoice(invoice_id)


def recent_activity(session: Session, client_id: int, limit: int = 15, *, user_id: int) -> list[dict]:
    return for_client(session, user_id, client_id).recent_activity(limit)


def approved_invoices(session: Session, client_id: int, month: str | None = None, *, user_id: int) -> list[Invoice]:
    return for_client(session, user_id, client_id).approved_invoices(month)


def approved_months(session: Session, client_id: int, *, user_id: int) -> list[str]:
    return for_client(session, user_id, client_id).approved_months()


# --- system/CLI internal helpers (no end-user actor; never expose in web routes) -------------
def get_or_create_client(session: Session, name: str, gstin: str) -> Client:
    client = session.scalar(select(Client).where(Client.gstin == gstin))
    if client is None:
        client = Client(client_name=name, gstin=gstin, state_code=gstin[:2])
        session.add(client)
        session.flush()
    return client


def system_get_client(session: Session, client_id: int) -> Client:
    client = session.get(Client, client_id)
    if client is None:
        raise NotFoundError(f"client {client_id}")
    return client


def system_create_document(session: Session, *, client_id: int, financial_year: str, file_name: str,
                           file_type: str, file_path: str, file_size: int, uploaded_by: int) -> Document:
    doc = Document(
        client_id=client_id, financial_year=financial_year, file_name=file_name,
        file_type=file_type, file_path=file_path, file_size=file_size, uploaded_by=uploaded_by,
    )
    session.add(doc)
    session.flush()
    return doc


def system_get_document(session: Session, client_id: int, document_id: int) -> Document:
    doc = session.scalar(select(Document).where(
        Document.document_id == document_id, Document.client_id == client_id))
    if doc is None:
        raise NotFoundError(f"document {document_id}")
    return doc


def system_get_invoice(session: Session, client_id: int, invoice_id: int) -> Invoice:
    invoice = session.scalar(select(Invoice).where(
        Invoice.invoice_id == invoice_id, Invoice.client_id == client_id))
    if invoice is None:
        raise NotFoundError(f"invoice {invoice_id}")
    return invoice


def set_document_status(doc: Document, new_status: str, failure_reason: str | None = None) -> None:
    doc.status = new_status
    doc.failure_reason = failure_reason[:500] if failure_reason else None


def save_invoice(session: Session, doc: Document, fields, *, extracted_by: str,
                 dup_key: str | None) -> Invoice:
    """Create the invoice for a document, or replace it if the document is read again."""
    invoice = doc.invoice
    if invoice is None:
        invoice = Invoice(client_id=doc.client_id, document_id=doc.document_id,
                          financial_year=doc.financial_year)
        session.add(invoice)
    else:
        invoice.items.clear()
    for name in INVOICE_FIELDS:
        setattr(invoice, name, getattr(fields, name))
    invoice.extracted_by = extracted_by
    invoice.dup_key = dup_key
    for number, line in enumerate(fields.items, start=1):
        invoice.items.append(Item(line_no=number, **{n: getattr(line, n) for n in ITEM_FIELDS}))
    session.flush()
    return invoice


def earlier_copy(session: Session, client_id: int, dup_key: str, before_invoice_id: int):
    """(invoice, file name) of the first invoice with this key that arrived earlier, or None."""
    return session.execute(
        select(Invoice, Document.file_name)
        .join(Document, Document.document_id == Invoice.document_id)
        .where(Invoice.client_id == client_id, Invoice.dup_key == dup_key,
               Invoice.invoice_id < before_invoice_id)
        .order_by(Invoice.invoice_id).limit(1)
    ).first()


def replace_validations(session: Session, invoice_id: int, findings) -> list:
    """Save the latest findings. Returns the ones that are still open.

    Rows a person already resolved (an accepted warning) are kept and not added again.
    Unresolved rows are replaced by the fresh results.
    """
    existing = session.scalars(select(Validation).where(Validation.invoice_id == invoice_id)).all()
    resolved = {(v.rule_id, v.field) for v in existing if v.resolved}
    for row in existing:
        if not row.resolved:
            session.delete(row)
    session.flush()
    still_open = []
    for f in findings:
        if (f.rule_id, f.field) in resolved:
            continue
        session.add(Validation(invoice_id=invoice_id, rule_id=f.rule_id, field=f.field,
                               severity=f.severity, message=f.message))
        still_open.append(f)
    session.flush()
    return still_open


# --- audit log (append-only) -----------------------------------------------------------------
def add_audit(session: Session, *, user_id: int | None, client_id: int | None, action: str,
              invoice_id: int | None = None, field_name: str | None = None,
              old_value: str | None = None, new_value: str | None = None) -> None:
    session.add(AuditLog(user_id=user_id, client_id=client_id, invoice_id=invoice_id,
                         action=action, field_name=field_name, old_value=old_value,
                         new_value=new_value))


def list_audit_log(session: Session, *, admin_user_id: int, client_id: int | None = None,
                   actor_user_id: int | None = None, action: str | None = None,
                   limit: int = 500) -> list[dict]:
    """Admin-only global audit log query."""
    require_admin(session, admin_user_id)
    query = (
        select(AuditLog, User.email, Client.client_name, Invoice.invoice_number)
        .join(User, User.user_id == AuditLog.user_id, isouter=True)
        .join(Client, Client.client_id == AuditLog.client_id, isouter=True)
        .join(Invoice, Invoice.invoice_id == AuditLog.invoice_id, isouter=True)
    )
    if client_id is not None:
        query = query.where(AuditLog.client_id == client_id)
    if actor_user_id is not None:
        query = query.where(AuditLog.user_id == actor_user_id)
    if action:
        query = query.where(AuditLog.action == action)
    rows = session.execute(query.order_by(AuditLog.audit_id.desc()).limit(limit)).all()
    return [{
        "audit_id": a.audit_id,
        "when": a.created_at,
        "who": email or "system",
        "action": a.action,
        "client": client_name or "",
        "invoice": invoice_number or "",
        "field": a.field_name or "",
        "old": a.old_value or "",
        "new": a.new_value or "",
    } for a, email, client_name, invoice_number in rows]


# --- users and assignments (for admin & setup) -----------------------------------------------
def get_user(session: Session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError(f"user {user_id}")
    return user


def assign_client(session: Session, user_id: int, client_id: int) -> None:
    """Grant `user_id` access to `client_id` (idempotent)."""
    get_user(session, user_id)
    system_get_client(session, client_id)
    if session.get(Assignment, (user_id, client_id)) is None:
        session.add(Assignment(user_id=user_id, client_id=client_id))
        session.flush()


def unassign_client(session: Session, user_id: int, client_id: int) -> bool:
    res = session.execute(
        delete(Assignment).where(Assignment.user_id == user_id, Assignment.client_id == client_id)
    )
    session.flush()
    return bool(res.rowcount)


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.email)))


def list_all_clients(session: Session) -> list[Client]:
    return list(session.scalars(select(Client).order_by(Client.client_name)))


def list_assignments(session: Session) -> list[tuple[User, Client]]:
    rows = session.execute(
        select(User, Client)
        .join(Assignment, Assignment.user_id == User.user_id)
        .join(Client, Client.client_id == Assignment.client_id)
        .order_by(User.email, Client.client_name)
    ).all()
    return [(u, c) for u, c in rows]

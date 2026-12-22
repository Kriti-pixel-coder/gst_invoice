"""Make export files from approved invoices. Every export is written to the audit log."""

import logging
import re
import time
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.exporters.common import ExportError
from app.exporters.csv_export import invoices_csv, items_csv
from app.exporters.register import Register, build_register, register_csv
from app.exporters.tally_xml import TallyLedgers, build_tally_xml, required_ledgers
from app.logging_config import log_event
from app.storage import repositories as repo

log = logging.getLogger(__name__)


@dataclass
class ExportFile:
    name: str
    data: bytes
    mime: str
    count: int
    skipped: list[tuple[str, str]] = field(default_factory=list)
    ledgers_needed: dict = field(default_factory=dict)


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_") or "client"


def _load(session: Session, user_id: int, client_id: int, month: str | None):
    scope = repo.for_client(session, user_id, client_id)
    invoices = scope.approved_invoices(month)
    if not invoices:
        raise ExportError("There are no approved invoices" + (f" for {month}." if month else "."))
    return scope, scope.client, invoices


def _stem(client, month) -> str:
    return f"{_slug(client.client_name)}_{month or 'all'}"


def _audit(scope: repo.ClientScope, kind: str, month: str | None, count: int) -> None:
    scope.add_audit(action="export", field_name=kind, new_value=f"{month or 'all months'}: {count} invoice(s)")


def preview_register(session: Session, client_id: int, month: str | None, *, user_id: int) -> Register:
    scope = repo.for_client(session, user_id, client_id)
    return build_register(scope.approved_invoices(month), month)


def export_csv(session: Session, *, user_id: int, client_id: int, month: str | None = None,
               by_line: bool = False) -> ExportFile:
    started = time.monotonic()
    scope, client, invoices = _load(session, user_id, client_id, month)
    approvers = {i.approved_by: repo.get_user(session, i.approved_by).email for i in invoices if i.approved_by}
    data = items_csv(invoices) if by_line else invoices_csv(invoices, approvers)
    kind = "csv_lines" if by_line else "csv"
    _audit(scope, kind, month, len(invoices))
    log_event(log, "export.generated", user_id=user_id, client_id=client_id, kind=kind,
              count=len(invoices), duration_ms=int((time.monotonic() - started) * 1000))
    suffix = "line_items" if by_line else "purchases"
    return ExportFile(f"{_stem(client, month)}_{suffix}.csv", data, "text/csv", len(invoices))


def export_register(session: Session, *, user_id: int, client_id: int, month: str) -> ExportFile:
    started = time.monotonic()
    scope, client, invoices = _load(session, user_id, client_id, month)
    register = build_register(invoices, month)
    _audit(scope, "register", month, len(register.rows))
    log_event(log, "export.generated", user_id=user_id, client_id=client_id, kind="register",
              count=len(register.rows), duration_ms=int((time.monotonic() - started) * 1000))
    return ExportFile(f"{_stem(client, month)}_purchase_register.csv", register_csv(register), "text/csv",
                      len(register.rows))


def export_tally(session: Session, *, user_id: int, client_id: int, month: str | None = None,
                 company_name: str | None = None, ledgers: TallyLedgers = TallyLedgers()) -> ExportFile:
    started = time.monotonic()
    scope, client, invoices = _load(session, user_id, client_id, month)
    built = build_tally_xml(invoices, company_name or client.client_name, ledgers)
    _audit(scope, "tally_xml", month, len(built.exported))
    log_event(log, "export.generated", user_id=user_id, client_id=client_id, kind="tally_xml",
              count=len(built.exported), skipped=len(built.skipped),
              duration_ms=int((time.monotonic() - started) * 1000))
    return ExportFile(f"{_stem(client, month)}_tally_purchase_vouchers.xml", built.xml, "application/xml",
                      len(built.exported), built.skipped, required_ledgers(built.exported, ledgers))

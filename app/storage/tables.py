"""The 8 tables. This file only describes what is stored; it contains no logic.

Money is stored exactly (never as float): as text on SQLite, as NUMERIC on other databases.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (Boolean, DateTime, ForeignKey, Index, Numeric, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app.domain import status


class Money(TypeDecorator):
    """Exact decimals on every database."""
    impl = Numeric
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "sqlite":
            return dialect.type_descriptor(String(40))
        return dialect.type_descriptor(Numeric(18, 4))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        value = Decimal(value)
        return format(value, "f") if dialect.name == "sqlite" else value

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    user_id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    role: Mapped[str] = mapped_column(String(20), default="staff")      # admin or staff
    password_hash: Mapped[str] = mapped_column(String(255))             # never the real password
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, default=None)


class Client(Base):
    __tablename__ = "clients"

    client_id: Mapped[int] = mapped_column(primary_key=True)
    client_name: Mapped[str] = mapped_column(String(200))
    gstin: Mapped[str] = mapped_column(String(15), unique=True)
    state_code: Mapped[str] = mapped_column(String(2))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Assignment(Base):
    """One row means: this user may see this client."""
    __tablename__ = "assignments"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.client_id"), primary_key=True)


class Document(Base):
    """The uploaded file and where it is in processing."""
    __tablename__ = "documents"

    document_id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.client_id"), index=True)
    financial_year: Mapped[str] = mapped_column(String(7))               # "2026-27"
    file_name: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(10))                   # pdf, jpg, png
    file_path: Mapped[str] = mapped_column(String(500))
    file_size: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), default=status.QUEUED, index=True)
    failure_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    invoice: Mapped["Invoice | None"] = relationship(back_populates="document", uselist=False)


class Invoice(Base):
    """The data read from one document."""
    __tablename__ = "invoices"
    __table_args__ = (Index("ix_invoices_client_dup", "client_id", "dup_key"),)

    invoice_id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.client_id"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.document_id"), unique=True)
    financial_year: Mapped[str] = mapped_column(String(7))
    supplier_name: Mapped[str | None] = mapped_column(String(200))
    supplier_gstin: Mapped[str | None] = mapped_column(String(20))
    buyer_name: Mapped[str | None] = mapped_column(String(200))
    buyer_gstin: Mapped[str | None] = mapped_column(String(20))
    invoice_number: Mapped[str | None] = mapped_column(String(40))
    invoice_date: Mapped[str | None] = mapped_column(String(30))         # as read; ISO when it parsed
    place_of_supply: Mapped[str | None] = mapped_column(String(60))
    reverse_charge: Mapped[bool | None] = mapped_column(Boolean)
    taxable_total: Mapped[Decimal | None] = mapped_column(Money)
    cgst_total: Mapped[Decimal | None] = mapped_column(Money)
    sgst_total: Mapped[Decimal | None] = mapped_column(Money)
    igst_total: Mapped[Decimal | None] = mapped_column(Money)
    cess_total: Mapped[Decimal | None] = mapped_column(Money)
    round_off: Mapped[Decimal | None] = mapped_column(Money)
    invoice_total: Mapped[Decimal | None] = mapped_column(Money)
    extracted_by: Mapped[str] = mapped_column(String(20), default="pdf_text")  # pdf_text or ocr
    # supplier GSTIN | invoice number without punctuation | financial year. NOT unique: a second
    # copy must still be saved so a person can see it and reject it.
    dup_key: Mapped[str | None] = mapped_column(String(120))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)

    document: Mapped[Document] = relationship(back_populates="invoice")
    items: Mapped[list["Item"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="Item.line_no")


class Item(Base):
    __tablename__ = "items"

    item_id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.invoice_id"), index=True)
    line_no: Mapped[int]
    description: Mapped[str | None] = mapped_column(Text)
    hsn_sac: Mapped[str | None] = mapped_column(String(20))
    quantity: Mapped[Decimal | None] = mapped_column(Money)
    unit: Mapped[str | None] = mapped_column(String(20))
    rate: Mapped[Decimal | None] = mapped_column(Money)
    discount: Mapped[Decimal | None] = mapped_column(Money)
    taxable_value: Mapped[Decimal | None] = mapped_column(Money)
    tax_rate_percent: Mapped[Decimal | None] = mapped_column(Money)
    cgst: Mapped[Decimal | None] = mapped_column(Money)
    sgst: Mapped[Decimal | None] = mapped_column(Money)
    igst: Mapped[Decimal | None] = mapped_column(Money)

    invoice: Mapped[Invoice] = relationship(back_populates="items")


class Validation(Base):
    """One row per rule an invoice failed. A passed rule has no row."""
    __tablename__ = "validations"

    validation_id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.invoice_id"), index=True)
    rule_id: Mapped[str] = mapped_column(String(40))                     # e.g. GSTIN_CHECKSUM
    field: Mapped[str] = mapped_column(String(60))                       # e.g. supplier_gstin
    severity: Mapped[str] = mapped_column(String(10))                    # error or warning
    message: Mapped[str] = mapped_column(Text)                           # plain sentence for staff
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)


class AuditLog(Base):
    """Who did what. Rows are only ever added, never changed or deleted."""
    __tablename__ = "audit_log"

    audit_id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"))  # empty = the system
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.client_id"), index=True, nullable=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.invoice_id"))
    field_name: Mapped[str | None] = mapped_column(String(60))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(30))                      # edit, approve, accept_warning, ...
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

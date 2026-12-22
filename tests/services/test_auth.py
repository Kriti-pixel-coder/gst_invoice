import pytest
from sqlalchemy import select

from app.services import auth
from app.storage.db import session_scope
from app.storage.tables import AuditLog, User

GOOD = "correct horse battery"


def test_password_round_trip_and_argon2_salting():
    first, second = auth.hash_password(GOOD), auth.hash_password(GOOD)
    assert first.startswith("$argon2id$")
    assert first != second                                   # fresh salt each time
    assert auth.verify_password(GOOD, first)
    assert not auth.verify_password("wrong password!", first)


@pytest.mark.parametrize("stored", ["!", "", None, "scrypt$bad", "md5$1$2$3$4$5", "scrypt$x$8$1$AAAA$AAAA", "$argon2id$bad"])
def test_things_that_are_not_hashes_never_match(stored):
    assert not auth.verify_password("!", stored)
    assert not auth.verify_password("", stored)


def test_create_then_authenticate_and_audit(engine):
    with session_scope(engine) as s:
        made = auth.create_user(s, "  Priya@Firm.IN ", GOOD, "admin")
    with session_scope(engine) as s:
        assert auth.authenticate(s, "priya@firm.in", GOOD) == made
        assert auth.authenticate(s, "PRIYA@firm.in", GOOD) == made     # email case does not matter
        assert auth.authenticate(s, "priya@firm.in", "nope nope nope") is None
        assert auth.authenticate(s, "nobody@firm.in", GOOD) is None
        auth.record_logout(s, made.user_id)
    with session_scope(engine) as s:
        actions = [a.action for a in s.scalars(select(AuditLog).order_by(AuditLog.audit_id))]
        assert actions == ["login", "login", "login_failed", "logout"]


def test_the_password_is_never_stored_in_clear(engine):
    with session_scope(engine) as s:
        auth.create_user(s, "a@firm.in", GOOD)
    with session_scope(engine) as s:
        assert GOOD not in s.query(User).one().password_hash


def test_server_side_lockout_blocks_even_the_right_password(engine):
    with session_scope(engine) as s:
        auth.create_user(s, "a@firm.in", GOOD)
    for attempt in range(auth.MAX_FAILURES - 1):
        with session_scope(engine) as s:
            res = auth.login(s, "a@firm.in", "wrong password!!")
            assert res.account is None and res.locked_seconds == 0
    with session_scope(engine) as s:
        res = auth.login(s, "a@firm.in", "wrong password!!")
        assert res.account is None and res.locked_seconds == auth.LOCK_SECONDS
    with session_scope(engine) as s:
        # Even the right password is refused while locked
        res = auth.login(s, "a@firm.in", GOOD)
        assert res.account is None and res.locked_seconds > 0
        assert auth.authenticate(s, "a@firm.in", GOOD) is None


def test_inactive_user_cannot_authenticate_or_load(engine):
    with session_scope(engine) as s:
        acc = auth.create_user(s, "a@firm.in", GOOD)
        s.get(User, acc.user_id).is_active = False
    with session_scope(engine) as s:
        assert auth.authenticate(s, "a@firm.in", GOOD) is None
        assert auth.load_account(s, acc.user_id) is None


@pytest.mark.parametrize("email, password, role", [
    ("not-an-email", GOOD, "staff"), ("a@firm.in", "short", "staff"),
    ("a@firm.in", "a@firm.in", "staff"), ("a@firm.in", GOOD, "owner")])
def test_bad_sign_ups_are_refused(engine, email, password, role):
    with session_scope(engine) as s, pytest.raises(auth.AuthError):
        auth.create_user(s, email, password, role)


def test_duplicate_email_refused_but_a_passwordless_demo_user_can_be_claimed(engine):
    with session_scope(engine) as s:
        s.add(User(email="staff@demo.local", role="staff", password_hash="!"))
    with session_scope(engine) as s:
        assert auth.authenticate(s, "staff@demo.local", "!") is None
        assert not auth.has_real_accounts(s)
        claimed = auth.create_user(s, "staff@demo.local", GOOD)
    with session_scope(engine) as s:
        assert auth.has_real_accounts(s)
        assert s.query(User).count() == 1 and auth.authenticate(s, "staff@demo.local", GOOD) == claimed
        with pytest.raises(auth.AuthError):
            auth.create_user(s, "STAFF@demo.local", GOOD)


def test_change_password(engine):
    with session_scope(engine) as s:
        account = auth.create_user(s, "a@firm.in", GOOD)
    with session_scope(engine) as s, pytest.raises(auth.AuthError):
        auth.change_password(s, account.user_id, "wrong wrong wrong", "brand new password")
    with session_scope(engine) as s, pytest.raises(auth.AuthError):
        auth.change_password(s, account.user_id, GOOD, "short")
    with session_scope(engine) as s:
        auth.change_password(s, account.user_id, GOOD, "brand new password")
    with session_scope(engine) as s:
        assert auth.authenticate(s, "a@firm.in", GOOD) is None
        assert auth.authenticate(s, "a@firm.in", "brand new password")


def test_load_account_refuses_a_missing_or_passwordless_user(engine):
    with session_scope(engine) as s:
        demo = User(email="d@demo.local", role="staff", password_hash="!")
        s.add(demo)
        s.flush()
        real = auth.create_user(s, "a@firm.in", GOOD)
        assert auth.load_account(s, demo.user_id) is None
        assert auth.load_account(s, 9999) is None
        assert auth.load_account(s, real.user_id) == real


def test_login_succeeds_during_concurrent_ingestion_or_write(engine, tmp_path):
    """Regression test: login must not fail with 'database is locked' while ingestion runs."""
    import time
    from sqlalchemy import text
    from app.services.ingest import ingest_file
    from .helpers import add_client, valid_invoice
    import pymupdf

    with session_scope(engine) as s:
        mode = s.execute(text("PRAGMA journal_mode")).scalar()
        assert mode.lower() == "wal"
        admin = auth.create_user(s, "admin@firm.in", GOOD, role="admin")
    client_id = add_client(engine, assign_to=admin.user_id)

    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Sample")
    pdf = doc.tobytes()
    fields = valid_invoice()

    def slow_extractor(_text):
        # Simulate slow Groq call; SQLite write lock must NOT be held here
        with session_scope(engine) as login_s:
            res = auth.login(login_s, "admin@firm.in", GOOD)
            assert res.account is not None and res.account.email == "admin@firm.in"
        time.sleep(0.05)
        return fields

    text_out = f"{fields.supplier_gstin} {fields.buyer_gstin} {fields.invoice_number} {fields.taxable_total} {fields.invoice_total}"
    with session_scope(engine) as s:
        outcome = ingest_file(
            s, client_id=client_id, user_id=admin.user_id, file_name="inv.pdf",
            data=pdf, upload_dir=tmp_path / "up", financial_year="2026-27",
            reader=lambda d, n: (text_out, "pdf_text", []), extractor=slow_extractor,
        )
    assert outcome.status in ("approved", "needs_review")

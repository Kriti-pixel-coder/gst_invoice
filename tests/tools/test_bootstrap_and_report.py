"""Tests for bootstrap pipeline and extraction accuracy report."""

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.services import auth
from app.storage.db import make_engine, session_scope
from app.storage.tables import Document, User
from tools.accuracy_report import render_html, render_markdown, run_evaluation
from tools.bootstrap import bootstrap
from tools.build_release import build_release

SAMPLES = Path(__file__).resolve().parents[2] / "data" / "samples"
pytestmark = pytest.mark.skipif(not (SAMPLES / "answer_keys").exists(), reason="generate the samples first")


def test_bootstrap_default_starts_clean_with_zero_samples(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "")
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    db_url = f"sqlite:///{tmp_path / 'clean.db'}"
    upload_dir = tmp_path / "uploads"
    summary = bootstrap(db_url=db_url, upload_dir=upload_dir)
    assert summary["mode"] == "clean" and summary["samples_loaded"] == 0
    engine = make_engine(db_url)
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(Document)) == 0
        assert s.scalar(select(func.count()).select_from(User)) == 0


def test_bootstrap_creates_db_admin_and_ingests_samples_when_requested(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'boot.db'}"
    upload_dir = tmp_path / "uploads"

    summary = bootstrap(
        db_url=db_url,
        upload_dir=upload_dir,
        samples_dir=SAMPLES,
        admin_email="admin@firm.in",
        admin_password="super-strong-password-123",
        with_samples=True,
        extractor_mode="answer_key",
        limit=5,
    )
    assert summary["skipped"] is False and summary["total"] == 5

    engine = make_engine(db_url)
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(Document)) == 5
        admin = auth.authenticate(s, "admin@firm.in", "super-strong-password-123")
        assert admin is not None and admin.role == "admin"
        assert s.scalar(select(func.count()).select_from(User)) == 1

    # Stored files exist in upload_dir
    assert len(list(upload_dir.rglob("*.*"))) == 5

    # Second run is idempotent
    second = bootstrap(
        db_url=db_url,
        upload_dir=upload_dir,
        samples_dir=SAMPLES,
        admin_email="admin@firm.in",
        admin_password="super-strong-password-123",
        with_samples=True,
        extractor_mode="answer_key",
        limit=5,
    )
    assert second["skipped"] is True and second["existing_documents"] == 5


def test_accuracy_report_offline_mode_is_clearly_labelled(tmp_path):
    report = run_evaluation(samples_dir=SAMPLES, offline=True, limit=10)
    assert report["live_groq"] is False and report["total_invoices"] == 10
    md = render_markdown(report)
    assert "OFFLINE / SIMULATED MODE" in md
    assert "Dev vs Holdout" in md
    assert "GSTIN Exact-Match Before vs After OCR Repair" in md
    assert "Validator Performance" in md
    html_out = render_html(md)
    assert "<title>Extraction &amp; Validation Accuracy Report</title>" in html_out


def test_build_release_excludes_secrets_databases_and_samples(tmp_path):
    import zipfile
    archive_path, checksum_path = build_release(out_dir=tmp_path)
    assert archive_path.exists() and checksum_path.exists()
    with zipfile.ZipFile(archive_path) as zf:
        names = zf.namelist()
    assert any(n.endswith("/README.md") for n in names)
    assert any(n.endswith("/CHANGELOG.md") for n in names)
    assert not any(n.endswith("/.env") for n in names)
    assert not any(n.endswith(".db") for n in names)
    assert not any("/data/samples/" in n for n in names)

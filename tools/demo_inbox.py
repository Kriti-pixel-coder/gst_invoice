"""Load the sample invoices into a database the way the app will, and print what happened.

    python -m tools.demo_inbox --samples data/samples --db sqlite:///demo_inbox.db --reset

It stands in for the AI step by taking each invoice's fields from its answer key, then runs the
real save, rules, status and duplicate logic. Open the .db file with any SQLite viewer to look.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from app.domain import status
from app.services.process import process_invoice
from app.storage import repositories as repo
from app.storage.db import init_db, make_engine, session_scope
from app.storage.tables import User, Validation
from tools.sample_fields import fields_from_key


def load_samples(engine, samples: Path, today=None) -> dict:
    """Process every answer key in id order (like an inbox). Returns {invoice id: (document id, client id)}."""
    keys = [json.loads(p.read_text()) for p in sorted((samples / "answer_keys").glob("INV-*.json"))]
    placed = {}
    with session_scope(engine) as session:
        user = session.scalar(select(User).where(User.email == "demo@example.com"))
        if user is None:
            # "!" can never match a real password hash, so this account cannot log in
            user = User(email="demo@example.com", role="staff", password_hash="!")
            session.add(user)
            session.flush()
        user_id = user.user_id
    for key in keys:
        with session_scope(engine) as session:  # one unit of work per invoice, like one upload
            client = repo.get_or_create_client(session, key["client"]["name"], key["client"]["gstin"])
            file_path = samples / "files" / key["file"]
            doc = repo.system_create_document(
                session, client_id=client.client_id, financial_year=key["financial_year"],
                file_name=key["file"], file_type=key["file"].rsplit(".", 1)[-1],
                file_path=str(file_path), file_size=file_path.stat().st_size if file_path.exists() else 0,
                uploaded_by=user_id)
            result = process_invoice(session, client_id=client.client_id, document_id=doc.document_id,
                                     fields=fields_from_key(key), today=today)
            placed[key["id"]] = (doc.document_id, client.client_id, result.status)
    return placed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--samples", type=Path, default=Path("data/samples"))
    parser.add_argument("--db", default="sqlite:///demo_inbox.db")
    parser.add_argument("--reset", action="store_true", help="delete the database file first")
    args = parser.parse_args()
    if args.reset and args.db.startswith("sqlite:///"):
        Path(args.db.removeprefix("sqlite:///")).unlink(missing_ok=True)

    engine = make_engine(args.db)
    init_db(engine)
    placed = load_samples(engine, args.samples)

    print(f"Processed {len(placed)} invoices.\n")
    print("Status of every document:")
    for name, n in sorted(Counter(s for *_, s in placed.values()).items()):
        print(f"  {name:<13}{n}")
    with session_scope(engine) as session:
        rows = session.scalars(select(Validation)).all()
    print("\nFindings saved in the Validation table:")
    for (rule, severity), n in sorted(Counter((r.rule_id, r.severity) for r in rows).items()):
        print(f"  {rule:<28}{severity:<9}{n}")
    print(f"\nDatabase: {args.db}")


if __name__ == "__main__":
    main()

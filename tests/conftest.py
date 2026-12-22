import pytest

from app.storage.db import init_db, make_engine


@pytest.fixture
def engine(tmp_path):
    """A fresh SQLite file per test, so a second session really starts from what was saved."""
    engine = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    return engine

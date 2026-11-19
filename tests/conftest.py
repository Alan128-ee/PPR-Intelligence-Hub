import pytest
from fastapi.testclient import TestClient

from backend import bootstrap, db
from backend.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'engine', db.make_engine(f'sqlite:///{(tmp_path / "test.sqlite3").as_posix()}'))
    factory = db.sessionmaker(db.engine, expire_on_commit=False)
    monkeypatch.setattr(db, 'Sessions', factory)
    monkeypatch.setattr(bootstrap, 'Sessions', factory)
    bootstrap.initialize()
    with TestClient(app) as client:
        yield client
    db.engine.dispose()

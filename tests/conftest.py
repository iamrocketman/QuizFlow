import os
import sys

import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quizflow import create_app  # noqa: E402

PG = os.getenv("TEST_DATABASE_URL")
if PG:
    assert "test" in PG, "TEST_DATABASE_URL is wiped by the tests; its name must contain 'test'"


@pytest.fixture
def db_url(tmp_path):
    if not PG:
        return f"sqlite:///{tmp_path}/t.db"
    engine = create_engine(PG, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    return PG


@pytest.fixture
def app(db_url, monkeypatch):
    monkeypatch.delenv("MAIL_SERVER", raising=False)
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "correct-horse")
    app = create_app({"DATABASE_URL": db_url, "SECRET_KEY": "k" * 32, "ADMIN_PASSWORD": "correct-horse"})
    yield app
    from quizflow.models import db
    with app.app_context():
        db.session.remove()
        db.engine.dispose()


class Browser:
    """A test client with its own cookies that sends the CSRF header."""

    def __init__(self, app):
        self.client = app.test_client()

    def __call__(self, method, path, /, expect=200, **data):
        r = self.client.open("/api" + path, method=method, json=data if method != "GET" else None,
                             headers={"X-QuizFlow": "1"})
        assert r.status_code == expect, (r.status_code, r.get_data(as_text=True))
        return r.get_json()


@pytest.fixture
def browser(app):
    return lambda: Browser(app)


@pytest.fixture
def admin(browser):
    b = browser()
    b("POST", "/staff/login", username="admin", password="correct-horse")
    return b

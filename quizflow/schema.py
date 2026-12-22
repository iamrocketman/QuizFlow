"""Creates tables and brings older QuizFlow databases up to date.

Runs once per process, on the first API request. Additive only: it never
drops a table, a column or a row.
"""
from threading import Lock

from sqlalchemy import inspect, text

from .models import db

_lock = Lock()


def ensure_schema(app):
    if app.extensions.get("quizflow_schema_ready"):
        return
    with _lock:
        if app.extensions.get("quizflow_schema_ready"):
            return
        with db.engine.begin() as conn:
            postgres = conn.dialect.name == "postgresql"
            if postgres:  # several serverless instances may start together
                conn.execute(text("SELECT pg_advisory_xact_lock(774411)"))
            db.metadata.create_all(conn)
            _add_missing_columns(conn, postgres)
        app.extensions["quizflow_schema_ready"] = True


def _add_missing_columns(conn, postgres):
    inspector = inspect(conn)
    quote = conn.dialect.identifier_preparer.quote
    added = set()
    for table in db.metadata.sorted_tables:
        existing = {c["name"]: c for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing:
                continue
            kind = column.type.compile(conn.dialect)
            conn.execute(text(
                f"ALTER TABLE {quote(table.name)} ADD COLUMN {quote(column.name)} {kind}"))
            added.add((table.name, column.name))

        if postgres and table.name == "submissions":
            code = existing.get("access_code")
            if code and (getattr(code["type"], "length", None) or 20) < 20:
                conn.execute(text(
                    "ALTER TABLE submissions ALTER COLUMN access_code TYPE VARCHAR(20)"))

    if ("submissions", "quiz_id") in added:
        # Older submissions only recorded the access code.
        conn.execute(text(
            "UPDATE submissions SET quiz_id = (SELECT q.id FROM quizzes q "
            "WHERE q.quiz_access_code = submissions.access_code) "
            "WHERE access_code IS NOT NULL"))

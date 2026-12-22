"""Shared helpers: request parsing, sessions, rate limits and grading."""
import re
import secrets
from datetime import timedelta
from functools import wraps

from flask import g, jsonify, request, session

from .models import RateEvent, Teacher, db, utcnow

EMAIL_RE = re.compile(r"^[^\s@<>\",;]+@[^\s@<>\",;]+\.[^\s@<>\",;]+$")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no look-alikes


class ApiError(Exception):
    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.message, self.status, self.extra = message, status, extra


def ok(**data):
    return jsonify(success=True, **data)


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("The request must be a JSON object.")
    return data


def text_field(data, key, label, limit, required=True):
    value = data.get(key)
    value = value.strip() if isinstance(value, str) else ""
    if required and not value:
        raise ApiError(f"{label} is required.")
    if len(value) > limit:
        raise ApiError(f"{label} can be at most {limit} characters.")
    return value


def email_field(data, key="email"):
    value = text_field(data, key, "Email address", 120).lower()
    if not EMAIL_RE.match(value):
        raise ApiError("Enter a valid email address.")
    return value


def int_field(data, key, label, low, high, default):
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ApiError(f"{label} must be a whole number from {low} to {high}.")
    return value


def iso(value):
    return value.isoformat(timespec="seconds") + "Z" if value else None


def new_code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


# --- Rate limiting: kept in the database because serverless instances share no memory

def _recent(key, minutes):
    return RateEvent.query.filter(
        RateEvent.key == key, RateEvent.created_at > utcnow() - timedelta(minutes=minutes)).count()


def client_key(action):
    return f"{action}:{request.remote_addr}"


def check_rate(key, limit, minutes):
    if _recent(key, minutes) >= limit:
        raise ApiError(f"Too many attempts. Try again in {minutes} minutes.", 429)


def record_rate(key):
    RateEvent.query.filter(RateEvent.created_at < utcnow() - timedelta(days=1)).delete()
    db.session.add(RateEvent(key=key))
    db.session.commit()


# --- Staff sessions

def load_staff():
    """Sets g.role to 'admin', 'teacher' or None, rechecking the database."""
    g.role, g.teacher = None, None
    if session.get("role") == "admin":
        g.role = "admin"
    elif session.get("role") == "teacher":
        teacher = db.session.get(Teacher, session.get("teacher_id"))
        if teacher and teacher.is_active and teacher.session_version == session.get("version"):
            g.role, g.teacher = "teacher", teacher
        else:
            session.clear()


def staff_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        load_staff()
        if not g.role:
            raise ApiError("Sign in to continue.", 401)
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        load_staff()
        if g.role != "admin":
            raise ApiError("Sign in as an admin to continue.", 401 if not g.role else 403)
        return view(*args, **kwargs)
    return wrapper


# --- Grading

def grade(quiz, answers):
    """Marks multiple choice now; written answers wait for a teacher."""
    details = []
    for q in quiz.questions:
        given = answers.get(str(q.id))
        row = {"id": q.id, "question_text": q.question_text}
        if q.is_written:
            given = given if isinstance(given, str) else ""
            row.update(type="written", user_selected_answer_text=given or "Not answered",
                       correct_answer_text=q.correct_answer, answered=bool(given.strip()),
                       # A blank answer needs no review.
                       is_correct=None if given.strip() else False)
        else:
            choices, right = q.choices, q.correct_index
            valid = isinstance(given, int) and not isinstance(given, bool) and 0 <= given < len(choices)
            row.update(type="multiple_choice", options=choices, answered=valid,
                       user_selected_answer_text=choices[given] if valid else "Not answered",
                       correct_answer_text=choices[right] if right is not None else "",
                       is_correct=bool(valid and given == right))
        details.append(row)
    return details


def apply_totals(submission, details):
    total = len(details)
    submission.detailed_results = details
    submission.score = sum(1 for d in details if d.get("is_correct"))
    submission.total_questions = total
    submission.pending_review = sum(1 for d in details if d.get("is_correct") is None)
    submission.percentage = round(submission.score / total * 100, 2) if total else 0

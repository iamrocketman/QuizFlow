"""Student API: join with a code, sit the quiz, see the result."""
import uuid
from datetime import timedelta

from flask import Blueprint, session
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError

from . import mailer
from .core import (ApiError, apply_totals, body, check_rate, client_key, email_field, grade, iso, ok,
                   record_rate, text_field)
from .models import Attempt, Quiz, Submission, User, db, utcnow

bp = Blueprint("student", __name__, url_prefix="/api")

GRACE = timedelta(seconds=20)  # allows for a slow connection at time-up
MAX_WRITTEN = 10000


def _find_user(email):
    return User.query.filter(func.lower(User.email) == email).first()


def _submission_for(user_id, quiz_id):
    return Submission.query.filter_by(user_id=user_id, quiz_id=quiz_id).first()


def _quiz_summary(quiz):
    return {"title": quiz.title, "description": quiz.description or "", "minutes": quiz.minutes,
            "questionCount": len(quiz.questions), "passMark": quiz.pass_percent}


@bp.post("/join")
def join():
    data = body()
    code = text_field(data, "code", "Access code", 20).upper()
    name = text_field(data, "name", "Full name", 100)
    email = email_field(data)

    # Only wrong codes count: a whole class may share one school IP address.
    key = client_key("code")
    check_rate(key, 40, 10)
    quiz = Quiz.query.filter(func.upper(Quiz.quiz_access_code) == code).first()
    if not quiz or not quiz.is_active or not quiz.questions:
        record_rate(key)
        raise ApiError("No open quiz uses that code. Check it with your teacher.", 404)

    user = _find_user(email)
    if not user:
        user = User(name=name, email=email, password="")
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:  # two tabs joined at once
            db.session.rollback()
            user = _find_user(email)

    attempt = Attempt.query.filter_by(user_id=user.id, quiz_id=quiz.id).first()
    if attempt and not attempt.submitted_at and utcnow() > attempt.deadline + GRACE:
        _finish(attempt)
    if _submission_for(user.id, quiz.id):
        if session.get("student_id") == user.id and session.get("quiz_id") == quiz.id:
            return ok(next="result")
        # Knowing a classmate's email must not reveal their result.
        raise ApiError("This email address has already taken this quiz.", 409)

    session.pop("student_id", None)
    session.update(student_id=user.id, quiz_id=quiz.id, student_name=name)
    return ok(next="quiz", quiz=_quiz_summary(quiz))


def _current():
    user = db.session.get(User, session["student_id"]) if session.get("student_id") else None
    quiz = db.session.get(Quiz, session["quiz_id"]) if session.get("quiz_id") else None
    if not user or not quiz:
        raise ApiError("Enter your access code to open a quiz.", 401)
    return user, quiz, Attempt.query.filter_by(user_id=user.id, quiz_id=quiz.id).first()


def _paper(quiz, attempt):
    return {
        "quiz": _quiz_summary(quiz),
        "secondsLeft": max(0, int((attempt.deadline - utcnow()).total_seconds())),
        "answers": attempt.answers or {},
        # The correct answer is deliberately absent.
        "questions": [{
            "id": q.id, "text": q.question_text, "type": "written" if q.is_written else "multiple_choice",
            "options": [] if q.is_written else q.choices,
            "maxWords": q.options.get("maxWords") if q.is_written and isinstance(q.options, dict) else None,
        } for q in quiz.questions],
    }


@bp.get("/quiz")
def get_quiz():
    user, quiz, attempt = _current()
    if attempt and not attempt.submitted_at and utcnow() > attempt.deadline + GRACE:
        _finish(attempt)
    submission = _submission_for(user.id, quiz.id)
    if submission:
        return ok(state="done", result=_result(submission, quiz))
    if not attempt:
        return ok(state="ready", quiz=_quiz_summary(quiz), student=user.name)
    return ok(state="running", student=user.name, **_paper(quiz, attempt))


@bp.post("/quiz/start")
def start():
    user, quiz, attempt = _current()
    if _submission_for(user.id, quiz.id):
        raise ApiError("You have already taken this quiz.", 409)
    if not attempt:
        if not quiz.is_active:
            raise ApiError("Your teacher has closed this quiz.", 409)
        now = utcnow()
        attempt = Attempt(user_id=user.id, quiz_id=quiz.id, started_at=now, answers={},
                          deadline=now + timedelta(minutes=quiz.minutes))
        db.session.add(attempt)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            attempt = Attempt.query.filter_by(user_id=user.id, quiz_id=quiz.id).one()
    return ok(state="running", student=user.name, **_paper(quiz, attempt))


def _clean_answers(quiz, raw):
    if not isinstance(raw, dict):
        raise ApiError("Answers must be an object.")
    clean = {}
    for q in quiz.questions:
        value = raw.get(str(q.id))
        if q.is_written and isinstance(value, str):
            clean[str(q.id)] = value[:MAX_WRITTEN]
        elif not q.is_written and type(value) is int and 0 <= value < len(q.choices):
            clean[str(q.id)] = value
    return clean


@bp.put("/quiz/answers")
def save_answers():
    _, quiz, attempt = _current()
    if not attempt or attempt.submitted_at or utcnow() > attempt.deadline + GRACE:
        raise ApiError("This quiz is no longer accepting answers.", 409)
    clean = _clean_answers(quiz, body().get("answers"))
    # Conditional, so a late save can never land after submission.
    db.session.execute(update(Attempt).where(
        Attempt.id == attempt.id, Attempt.submitted_at.is_(None)).values(answers=clean))
    db.session.commit()
    return ok(secondsLeft=max(0, int((attempt.deadline - utcnow()).total_seconds())))


@bp.post("/quiz/submit")
def submit():
    user, quiz, attempt = _current()
    if not attempt:
        raise ApiError("Start the quiz before submitting it.", 409)
    if not attempt.submitted_at:
        # Past the deadline only the answers already saved are marked.
        on_time = utcnow() <= attempt.deadline + GRACE
        _finish(attempt, _clean_answers(quiz, body().get("answers")) if on_time else None)
    submission = _submission_for(user.id, quiz.id)
    if not submission:
        raise ApiError("Your answers are still being marked. Reload in a moment.", 409)
    return ok(result=_result(submission, quiz))


def _finish(attempt, answers=None):
    """Closes the attempt and records its result in one transaction."""
    now = utcnow()
    values = {"submitted_at": min(now, attempt.deadline)}
    if answers is not None:
        values["answers"] = answers
    claimed = db.session.execute(update(Attempt).where(
        Attempt.id == attempt.id, Attempt.submitted_at.is_(None)).values(**values)).rowcount
    if not claimed:  # another request got here first
        db.session.commit()
        return
    db.session.flush()
    db.session.refresh(attempt)
    quiz = db.session.get(Quiz, attempt.quiz_id)
    submission = Submission(
        submission_id=str(uuid.uuid4()), user_id=attempt.user_id, quiz_id=quiz.id, quiz_title=quiz.title,
        access_code=quiz.quiz_access_code, submitted_at=attempt.submitted_at,
        quiz_start_time=attempt.started_at,
        quiz_duration_seconds=int((attempt.submitted_at - attempt.started_at).total_seconds()))
    apply_totals(submission, grade(quiz, attempt.answers or {}))
    db.session.add(submission)
    db.session.commit()
    _send_result_email(submission, quiz)


def _send_result_email(submission, quiz):
    if not mailer.student_emails_enabled():
        return
    lines = [f"Hi {submission.user.name},", "", f'Your answers for "{quiz.title}" are in.',
             f"Score: {submission.score} out of {submission.total_questions} ({submission.percentage:g}%)"]
    if submission.pending_review:
        lines.append(f"{submission.pending_review} written answer(s) still need to be marked, "
                     "so this score may go up.")
    mailer.send(submission.user.email, f"Your result: {quiz.title}", "\n".join(lines))


def _result(submission, quiz):
    details = []
    for d in submission.detailed_results or []:
        row = {"question": d.get("question_text"), "type": d.get("type", "multiple_choice"),
               "yours": d.get("user_selected_answer_text"), "correct": d.get("is_correct"),
               "answered": d.get("answered", True)}
        if quiz.reveals_answers:
            row["answer"] = d.get("correct_answer_text")
        details.append(row)
    return {
        "student": session.get("student_name") or submission.user.name,
        "quizTitle": submission.quiz_title or quiz.title, "score": submission.score,
        "total": submission.total_questions, "percentage": submission.percentage,
        "pending": submission.pending_review or 0, "passMark": quiz.pass_percent,
        "seconds": submission.quiz_duration_seconds, "submittedAt": iso(submission.submitted_at),
        "reference": submission.submission_id[:8].upper(), "details": details,
    }

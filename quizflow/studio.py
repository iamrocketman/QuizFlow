"""Staff API: sign-in, quiz editing and results. Teachers only see their own quizzes."""
import csv
import hmac
import io
import os

from flask import Blueprint, Response, g, session
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from .core import (ApiError, apply_totals, body, check_rate, client_key, int_field, iso, load_staff, new_code,
                   ok, record_rate, staff_required, text_field)
from .models import Attempt, PaymentRequest, Question, Quiz, Submission, Teacher, User, db, utcnow

bp = Blueprint("studio", __name__, url_prefix="/api")

# pbkdf2 rather than scrypt, which some Python builds lack.
HASH = "pbkdf2:sha256:600000"
DUMMY_HASH = generate_password_hash("unused", method=HASH)


def _me():
    if g.role == "admin":
        return {"role": "admin", "name": os.getenv("ADMIN_USERNAME", "admin"),
                "pendingPayments": PaymentRequest.query.filter_by(status="pending").count()}
    t = g.teacher
    return {"role": "teacher", "name": t.email, "mustChangePassword": t.must_change_password,
            "plan": {"name": t.plan, "limit": t.quiz_limit, "used": t.quizzes_used,
                     "expiresAt": iso(t.expires_at), "expired": t.expires_at < utcnow()}}


@bp.post("/staff/login")
def login():
    data = body()
    username = text_field(data, "username", "Username or email", 120)
    password = data.get("password") if isinstance(data.get("password"), str) else ""
    ip_key, name_key = client_key("login"), f"login-name:{username.lower()}"
    check_rate(ip_key, 10, 15)
    check_rate(name_key, 20, 15)

    admin_password = os.getenv("ADMIN_PASSWORD", "")
    is_admin = hmac.compare_digest(username.encode(), os.getenv("ADMIN_USERNAME", "admin").encode())
    if is_admin and admin_password and hmac.compare_digest(password.encode(), admin_password.encode()):
        session.clear()
        session.update(role="admin")
        session.permanent = True
        load_staff()
        return ok(me=_me())

    teacher = Teacher.query.filter_by(email=username.lower()).first()
    # Hash either way, so timing does not reveal which emails exist.
    matches = check_password_hash(teacher.password_hash if teacher else DUMMY_HASH, password)
    if teacher and matches and teacher.is_active:
        session.clear()
        session.update(role="teacher", teacher_id=teacher.id, version=teacher.session_version)
        session.permanent = True
        load_staff()
        return ok(me=_me())
    record_rate(ip_key)
    record_rate(name_key)
    raise ApiError("That username and password don't match.", 401)


@bp.post("/staff/logout")
def logout():
    session.clear()
    return ok()


@bp.get("/staff/me")
@staff_required
def me():
    return ok(me=_me())


@bp.post("/staff/password")
@staff_required
def change_password():
    if g.role != "teacher":
        raise ApiError("The admin password is set with the ADMIN_PASSWORD environment variable.")
    data = body()
    key = f"password:{g.teacher.id}"
    check_rate(key, 10, 15)
    if not check_password_hash(g.teacher.password_hash, str(data.get("current") or "")):
        record_rate(key)
        raise ApiError("Your current password is wrong.", 403)
    new = data.get("new") if isinstance(data.get("new"), str) else ""
    if not 10 <= len(new) <= 200:
        raise ApiError("Use a new password of at least 10 characters.")
    g.teacher.password_hash = generate_password_hash(new, method=HASH)
    g.teacher.must_change_password = False
    g.teacher.session_version += 1
    db.session.commit()
    session["version"] = g.teacher.session_version
    return ok()


# --- Quizzes

def _my_quizzes():
    query = Quiz.query
    return query if g.role == "admin" else query.filter_by(owner_id=g.teacher.id)


def _get_quiz(quiz_id):
    quiz = _my_quizzes().filter_by(id=quiz_id).first()
    if not quiz:
        raise ApiError("Quiz not found.", 404)
    return quiz


def _quiz_row(quiz, questions=0, submissions=0, pending=0):
    return {"id": quiz.id, "title": quiz.title, "code": quiz.quiz_access_code or "", "open": bool(quiz.is_active),
            "minutes": quiz.minutes, "questionCount": questions, "submissionCount": submissions,
            "pending": pending, "createdAt": iso(quiz.created_at)}


@bp.get("/studio/quizzes")
@staff_required
def list_quizzes():
    questions = dict(db.session.query(Question.quiz_id, func.count()).group_by(Question.quiz_id).all())
    subs = {q: (n, p) for q, n, p in db.session.query(
        Submission.quiz_id, func.count(), func.coalesce(func.sum(Submission.pending_review), 0)
    ).group_by(Submission.quiz_id)}
    return ok(quizzes=[_quiz_row(q, questions.get(q.id, 0), *map(int, subs.get(q.id, (0, 0))))
                       for q in _my_quizzes().order_by(Quiz.id.desc())])


def _full(quiz):
    data = _quiz_row(quiz, len(quiz.questions))
    data.update(description=quiz.description or "", passMark=quiz.pass_percent, showAnswers=quiz.reveals_answers)
    data["questions"] = [{
        "id": q.id, "text": q.question_text, "type": "written" if q.is_written else "multiple_choice",
        "options": [] if q.is_written else q.choices, "correct": None if q.is_written else q.correct_index,
        "sampleAnswer": q.correct_answer if q.is_written else "",
        "maxWords": q.options.get("maxWords") if q.is_written and isinstance(q.options, dict) else None,
    } for q in quiz.questions]
    return data


@bp.get("/studio/quizzes/<int:quiz_id>")
@staff_required
def get_quiz(quiz_id):
    return ok(quiz=_full(_get_quiz(quiz_id)))


def _apply(quiz, data):
    quiz.title = text_field(data, "title", "Quiz title", 200)
    quiz.description = text_field(data, "description", "Description", 2000, required=False)
    quiz.duration_minutes = int_field(data, "minutes", "Time limit", 1, 300, 20)
    quiz.time_limit = quiz.duration_minutes * 60
    quiz.pass_mark = int_field(data, "passMark", "Pass mark", 0, 100, 50)
    quiz.show_answers = data.get("showAnswers") is not False
    code = text_field(data, "code", "Access code", 20, required=False).upper() or new_code()
    if not code.isalnum() or not code.isascii() or len(code) < 4:
        raise ApiError("Use 4 to 20 letters and numbers for the access code.")
    with db.session.no_autoflush:
        clash = Quiz.query.filter(func.upper(Quiz.quiz_access_code) == code, Quiz.id != (quiz.id or 0)).first()
    if clash:
        raise ApiError(f"The code {code} is already used by another quiz.", 409)
    quiz.quiz_access_code = code

    items = data.get("questions")
    if not isinstance(items, list) or len(items) > 200:
        raise ApiError("A quiz can have up to 200 questions.")
    existing = {q.id: q for q in quiz.questions}
    kept = []
    for n, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ApiError(f"Question {n} is not valid.")
        q = existing.pop(item.get("id"), None) if isinstance(item.get("id"), int) else None
        q = q or Question()
        q.question_text = text_field(item, "text", f"Question {n}: the question text", 5000)
        q.order_index = n
        q.option_a = q.option_b = q.option_c = q.option_d = q.options = None
        if item.get("type") == "written":
            q.question_type = "essay"
            q.correct_answer = text_field(item, "sampleAnswer", f"Question {n}: the sample answer", 5000)
            q.options = {"maxWords": int_field(item, "maxWords", f"Question {n}: the word limit", 10, 2000, 300)}
        else:
            raw = item.get("options") if isinstance(item.get("options"), list) else []
            options = [o.strip() if isinstance(o, str) else "" for o in raw]
            while options and not options[-1]:
                options.pop()
            if not 2 <= len(options) <= 4 or not all(options):
                raise ApiError(f"Question {n} needs 2 to 4 options, filled in from A.")
            if any(len(o) > 500 for o in options):
                raise ApiError(f"Question {n}: an option can be at most 500 characters.")
            if len(set(options)) != len(options):
                raise ApiError(f"Question {n} has two identical options.")
            correct = item.get("correct")
            if type(correct) is not int or not 0 <= correct < len(options):
                raise ApiError(f"Question {n}: mark the correct option.")
            q.question_type = "multiple_choice"
            q.option_a, q.option_b, q.option_c, q.option_d = (options + [None] * 4)[:4]
            q.correct_answer = str(correct)
        kept.append(q)
    quiz.questions = kept


def _save(quiz):
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ApiError("That access code was just taken. Choose another.", 409)
    db.session.expire(quiz)
    return ok(quiz=_full(quiz))


def _require_live_plan():
    if g.role == "teacher" and g.teacher.expires_at < utcnow():
        raise ApiError("Your plan has expired. Renew it to create or open quizzes.", 403)


@bp.post("/studio/quizzes")
@staff_required
def create_quiz():
    _require_live_plan()
    quiz = Quiz(is_active=False, owner_id=g.teacher.id if g.teacher else None)
    _apply(quiz, body())
    if g.teacher:
        used = db.session.execute(update(Teacher).where(
            Teacher.id == g.teacher.id, Teacher.quizzes_used < Teacher.quiz_limit
        ).values(quizzes_used=Teacher.quizzes_used + 1)).rowcount
        if not used:
            raise ApiError("You have used every quiz in your plan.", 403)
    db.session.add(quiz)
    return _save(quiz)


@bp.put("/studio/quizzes/<int:quiz_id>")
@staff_required
def update_quiz(quiz_id):
    quiz = _get_quiz(quiz_id)
    if quiz.is_active:
        raise ApiError("Close the quiz before you edit it.", 409)
    if Attempt.query.filter(Attempt.quiz_id == quiz.id, Attempt.submitted_at.is_(None),
                            Attempt.deadline > utcnow()).first():
        raise ApiError("A student is still taking this quiz. Edit it when they finish.", 409)
    _apply(quiz, body())
    return _save(quiz)


@bp.post("/studio/quizzes/<int:quiz_id>/open")
@staff_required
def set_open(quiz_id):
    quiz = _get_quiz(quiz_id)
    opening = body().get("open") is True
    if opening:
        _require_live_plan()
        if not quiz.questions:
            raise ApiError("Add a question before you open this quiz.")
        for n, q in enumerate(quiz.questions, 1):
            if not q.is_written and q.correct_index is None:
                raise ApiError(f"Question {n} has no correct option. Edit the quiz to set it.")
        if not quiz.quiz_access_code:
            quiz.quiz_access_code = new_code()
    quiz.is_active = opening
    db.session.commit()
    return ok(open=opening, code=quiz.quiz_access_code)


@bp.delete("/studio/quizzes/<int:quiz_id>")
@staff_required
def delete_quiz(quiz_id):
    quiz = _get_quiz(quiz_id)
    # Results outlive the quiz; an admin can still export them.
    Submission.query.filter_by(quiz_id=quiz.id, quiz_title=None).update({"quiz_title": quiz.title})
    Submission.query.filter_by(quiz_id=quiz.id).update({"quiz_id": None})
    Attempt.query.filter_by(quiz_id=quiz.id).delete()
    db.session.delete(quiz)
    db.session.commit()
    return ok()


# --- Results

def _my_submissions():
    query = Submission.query.join(User, User.id == Submission.user_id)
    if g.role == "teacher":
        query = query.join(Quiz, Quiz.id == Submission.quiz_id).filter(Quiz.owner_id == g.teacher.id)
    return query


def _titles(rows):
    missing = {s.quiz_id for s in rows if not s.quiz_title and s.quiz_id}
    return {q.id: q.title for q in Quiz.query.filter(Quiz.id.in_(missing))} if missing else {}


@bp.get("/studio/results")
@staff_required
def results():
    rows = _my_submissions().order_by(Submission.submitted_at.desc()).limit(500).all()
    titles = _titles(rows)
    return ok(results=[{
        "id": s.id, "student": s.user.name, "email": s.user.email, "quizId": s.quiz_id,
        "quiz": s.quiz_title or titles.get(s.quiz_id, "Deleted quiz"), "score": float(s.score),
        "total": s.total_questions, "percentage": s.percentage, "pending": s.pending_review or 0,
        "submittedAt": iso(s.submitted_at)} for s in rows])


def _get_submission(submission_id):
    submission = _my_submissions().filter(Submission.id == submission_id).first()
    if not submission:
        raise ApiError("Result not found.", 404)
    return submission


@bp.get("/studio/results/<int:submission_id>")
@staff_required
def result_detail(submission_id):
    s = _get_submission(submission_id)
    return ok(result={"id": s.id, "student": s.user.name, "email": s.user.email, "score": s.score,
                      "total": s.total_questions, "percentage": s.percentage,
                      "pending": s.pending_review or 0, "details": s.detailed_results or []})


@bp.post("/studio/results/<int:submission_id>/mark")
@staff_required
def mark(submission_id):
    data = body()
    _get_submission(submission_id)
    # Locked, so two markers cannot overwrite each other.
    s = db.session.query(Submission).filter_by(id=submission_id).with_for_update().populate_existing().one()
    details = [dict(d) for d in s.detailed_results or []]
    index = int_field(data, "index", "Question", 0, max(0, len(details) - 1), None)
    if not details or details[index].get("type") != "written":
        raise ApiError("Only written answers can be marked by hand.")
    if not isinstance(data.get("correct"), bool):
        raise ApiError("Choose whether to give the mark.")
    details[index]["is_correct"] = data["correct"]
    apply_totals(s, details)
    db.session.commit()
    return ok(score=s.score, percentage=s.percentage, pending=s.pending_review)


def _csv_safe(value):
    """Stops a spreadsheet from running a student's name as a formula."""
    value = "" if value is None else str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@bp.get("/studio/results.csv")
@staff_required
def results_csv():
    rows = _my_submissions().order_by(Submission.submitted_at.desc()).all()
    titles = _titles(rows)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Student", "Email", "Quiz", "Score", "Questions", "Percentage", "Awaiting marking",
                     "Seconds taken", "Submitted (UTC)", "Reference"])
    for s in rows:
        writer.writerow([_csv_safe(v) for v in (
            s.user.name, s.user.email, s.quiz_title or titles.get(s.quiz_id, "Deleted quiz"), s.score,
            s.total_questions, s.percentage, s.pending_review or 0, s.quiz_duration_seconds,
            iso(s.submitted_at), s.submission_id)])
    # The BOM makes Excel read Bangla names correctly.
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=quizflow-results.csv"})

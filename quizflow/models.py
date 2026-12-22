"""Database models.

Table names match the original app so an existing database keeps working;
schema.py adds any columns that are missing.
"""
from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def utcnow():
    """Naive UTC, which is what the existing TIMESTAMP columns hold."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(db.Model):
    """A student. Students are identified by email and have no password."""
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False, default="")  # legacy, unused
    created_at = db.Column(db.DateTime, default=utcnow)


class Teacher(db.Model):
    __tablename__ = "teacher_accounts"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    must_change_password = db.Column(db.Boolean, nullable=False, default=True)
    # Bumped on every password change, which signs out other sessions.
    session_version = db.Column(db.Integer, nullable=False, default=1)
    plan = db.Column(db.String(50), nullable=False)
    quiz_limit = db.Column(db.Integer, nullable=False)
    quizzes_used = db.Column(db.Integer, nullable=False, default=0)
    expires_at = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)


class Quiz(db.Model):
    __tablename__ = "quizzes"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    # Legacy column: older rows hold either minutes or seconds.
    time_limit = db.Column(db.Integer, default=1200)
    duration_minutes = db.Column(db.Integer)
    pass_mark = db.Column(db.Integer)
    show_answers = db.Column(db.Boolean)
    is_active = db.Column(db.Boolean, default=False)
    quiz_access_code = db.Column(db.String(20), unique=True)
    owner_id = db.Column(db.Integer, index=True)  # teacher_accounts.id; NULL = admin
    created_at = db.Column(db.DateTime, default=utcnow)
    questions = db.relationship(
        "Question", backref="quiz", cascade="all, delete-orphan",
        order_by="Question.order_index, Question.id")

    @property
    def minutes(self):
        if self.duration_minutes:
            return self.duration_minutes
        legacy = self.time_limit or 20
        return legacy if legacy <= 300 else max(1, round(legacy / 60))

    @property
    def pass_percent(self):
        return 50 if self.pass_mark is None else self.pass_mark

    @property
    def reveals_answers(self):
        return self.show_answers is not False


class Question(db.Model):
    __tablename__ = "questions"
    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("quizzes.id"), nullable=False, index=True)
    question_text = db.Column(db.Text, nullable=False)
    question_type = db.Column(db.String(50), default="multiple_choice")
    option_a = db.Column(db.String(500))
    option_b = db.Column(db.String(500))
    option_c = db.Column(db.String(500))
    option_d = db.Column(db.String(500))
    options = db.Column(db.JSON)
    correct_answer = db.Column(db.Text, nullable=False)
    order_index = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=utcnow)

    @property
    def is_written(self):
        return self.question_type in ("essay", "written")

    @property
    def choices(self):
        cols = [self.option_a, self.option_b, self.option_c, self.option_d]
        if any(cols):
            return [c for c in cols if c]
        return [str(o) for o in self.options] if isinstance(self.options, list) else []

    @property
    def correct_index(self):
        """Older rows store an index, a letter or the option text itself."""
        raw = str(self.correct_answer if self.correct_answer is not None else "").strip()
        choices = self.choices
        # Rows with a JSON option list always stored the answer as text.
        if not any([self.option_a, self.option_b]) and raw in choices:
            return choices.index(raw)
        if raw.isdigit() and int(raw) < len(choices):
            return int(raw)
        if len(raw) == 1 and raw.upper() in "ABCD" and "ABCD".index(raw.upper()) < len(choices):
            return "ABCD".index(raw.upper())
        return choices.index(raw) if raw in choices else None


class Attempt(db.Model):
    """One student's sitting of one quiz. The server owns the clock."""
    __tablename__ = "attempts"
    __table_args__ = (db.UniqueConstraint("user_id", "quiz_id"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    quiz_id = db.Column(db.Integer, db.ForeignKey("quizzes.id"), nullable=False, index=True)
    started_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    deadline = db.Column(db.DateTime, nullable=False)
    answers = db.Column(db.JSON, nullable=False, default=dict)
    submitted_at = db.Column(db.DateTime)


class Submission(db.Model):
    __tablename__ = "submissions"
    id = db.Column(db.Integer, primary_key=True)
    submission_id = db.Column(db.String(36), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    quiz_id = db.Column(db.Integer, index=True)
    quiz_title = db.Column(db.String(200))
    score = db.Column(db.Integer, nullable=False)
    total_questions = db.Column(db.Integer, nullable=False)
    percentage = db.Column(db.Float, nullable=False)
    pending_review = db.Column(db.Integer, default=0)
    feedback = db.Column(db.Text)
    submitted_at = db.Column(db.DateTime, default=utcnow, index=True)
    detailed_results = db.Column(db.JSON)
    access_code = db.Column(db.String(20))
    quiz_start_time = db.Column(db.DateTime)
    quiz_duration_seconds = db.Column(db.Integer)
    user = db.relationship("User")


class PaymentRequest(db.Model):
    """A mobile-wallet payment waiting for an admin to check it."""
    __tablename__ = "payment_requests"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), nullable=False, index=True)
    trx_id = db.Column(db.String(50), unique=True, nullable=False)
    plan = db.Column(db.String(50), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    method = db.Column(db.String(10))
    sender = db.Column(db.String(20))
    # SHA-256 of the secret in the applicant's status link.
    token_hash = db.Column(db.String(64), index=True)
    created_account = db.Column(db.Boolean)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    reason = db.Column(db.Text)
    reviewed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow)


class Setting(db.Model):
    __tablename__ = "app_settings"
    key = db.Column(db.String(50), primary_key=True)
    value = db.Column(db.Text, nullable=False)


class RateEvent(db.Model):
    __tablename__ = "rate_events"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(200), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

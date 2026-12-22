"""Teacher plans, paid by bKash, Nagad or Upay and approved by an admin."""
import base64
import hashlib
import hmac
import os
import re
import secrets
from datetime import timedelta

from flask import Blueprint, current_app, request
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from . import mailer
from .core import (ApiError, admin_required, body, check_rate, client_key, email_field, iso, ok, record_rate,
                   text_field)
from .models import PaymentRequest, Teacher, db, utcnow
from .studio import HASH

bp = Blueprint("billing", __name__, url_prefix="/api")

PLAN_DAYS = 30
PLANS = {
    "Basic": {"price": 500, "quizzes": 10},
    "Standard": {"price": 1000, "quizzes": 15},
    "Premium": {"price": 1500, "quizzes": 20},
}
WALLETS = {"BKASH": "bKash", "NAGAD": "Nagad", "UPAY": "Upay"}
DEFAULT_NUMBER = "01759954385"
NOT_FOUND = "We could not find this transaction in our account."


def wallets():
    """Wallets people can pay to. Setting a number to nothing hides that wallet."""
    numbers = ((key, name, os.getenv(f"{key}_NUMBER", DEFAULT_NUMBER).strip()) for key, name in WALLETS.items())
    return [{"id": key, "name": name, "number": number} for key, name, number in numbers if number]


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _first_password(payment):
    """The first password for an account, derived so that it never has to be stored."""
    digest = hmac.new(current_app.secret_key.encode(), f"first-password:{payment.id}:{payment.token_hash}".encode(),
                      hashlib.sha256).digest()
    return base64.b32encode(digest).decode()[:14].lower()


@bp.post("/payments")
def submit_payment():
    key = client_key("payment")
    check_rate(key, 10, 60)
    record_rate(key)
    data = body()
    plan = PLANS.get(str(data.get("plan")))
    if not plan:
        raise ApiError("Choose a plan.")
    email = email_field(data)
    method = str(data.get("method") or "")
    if method not in {w["id"] for w in wallets()}:
        raise ApiError("Choose how you paid.")
    sender = re.sub(r"[\s-]", "", text_field(data, "sender", "The number you sent from", 20))
    match = re.fullmatch(r"(?:\+?88)?(01[3-9]\d{8})", sender, re.ASCII)
    if not match:
        raise ApiError("Enter the number you sent from, like 01712345678.")
    trx_id = re.sub(r"\s", "", text_field(data, "trxId", "The transaction ID", 40)).upper()
    if not re.fullmatch(r"[A-Z0-9]{6,20}", trx_id):
        raise ApiError("Enter the transaction ID from your confirmation SMS. It has only letters and numbers.")

    token = secrets.token_urlsafe(24)
    values = {"email": email, "plan": data["plan"], "amount": plan["price"], "method": method,
              "sender": match.group(1), "token_hash": _hash(token), "status": "pending", "reason": None,
              "reviewed_at": None, "created_at": utcnow()}
    # A transaction that was turned down can be sent again, for example after a mix-up.
    resent = db.session.execute(update(PaymentRequest).where(
        PaymentRequest.trx_id == trx_id, PaymentRequest.status == "rejected").values(**values)).rowcount
    if not resent:
        db.session.add(PaymentRequest(trx_id=trx_id, **values))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ApiError("This transaction ID has already been used. Check it and try again.", 409)

    link = f"{request.url_root}pay/status#{token}"
    mailer.notify_admin(f"QuizFlow payment to check: {trx_id}",
                        f"{email} says they sent {plan['price']} BDT by {WALLETS[method]} from {match.group(1)} "
                        f"for {data['plan']}.\nTransaction ID: {trx_id}\n\nCheck it: {request.url_root}admin#payments")
    mailer.send(email, "We are checking your QuizFlow payment",
                f"Thank you. We are checking transaction {trx_id} for the {data['plan']} plan.\n\n"
                f"Your login details will appear here as soon as it is confirmed:\n{link}\n\n"
                "Keep this link private: anyone who has it can see your first password.")
    return ok(token=token)


@bp.post("/payments/status")
def payment_status():
    """What the applicant's status page shows. POST keeps the token out of server logs."""
    token = text_field(body(), "token", "The link", 100)
    payment = PaymentRequest.query.filter_by(token_hash=_hash(token)).first()
    if not payment:
        raise ApiError("This payment link is not valid.", 404)
    data = {"status": payment.status, "email": payment.email, "plan": payment.plan, "amount": payment.amount,
            "trxId": payment.trx_id, "reason": payment.reason}
    if payment.status == "approved":
        teacher = Teacher.query.filter_by(email=payment.email).first()
        # Only until the teacher picks a password, and never for an account that already existed.
        if payment.created_account and teacher and teacher.must_change_password and teacher.session_version == 1:
            data["password"] = _first_password(payment)
    return ok(**data)


@bp.get("/studio/payments")
@admin_required
def list_payments():
    rows = PaymentRequest.query.order_by(PaymentRequest.status != "pending", PaymentRequest.created_at.desc()).limit(300)
    return ok(payments=[{"id": p.id, "email": p.email, "trxId": p.trx_id, "plan": p.plan, "amount": p.amount,
                         "method": WALLETS.get(p.method, "bKash"), "sender": p.sender, "status": p.status,
                         "reason": p.reason, "createdAt": iso(p.created_at)} for p in rows])


def _claim(payment_id, status, reason=None):
    """Moves a pending payment on exactly once, even if two admins click together."""
    changed = db.session.execute(update(PaymentRequest).where(
        PaymentRequest.id == payment_id, PaymentRequest.status == "pending"
    ).values(status=status, reason=reason, reviewed_at=utcnow())).rowcount
    if not changed:
        db.session.rollback()
        raise ApiError("This payment has already been reviewed.", 409)
    return db.session.get(PaymentRequest, payment_id)


@bp.post("/studio/payments/<int:payment_id>/approve")
@admin_required
def approve(payment_id):
    payment = _claim(payment_id, "approved")
    teacher = Teacher.query.filter_by(email=payment.email).first()
    password = None
    now = utcnow()
    if teacher:  # renewal: keep unused days, start a fresh quiz allowance
        teacher.expires_at = max(teacher.expires_at, now) + timedelta(days=PLAN_DAYS)
        teacher.is_active = True
    else:
        password = _first_password(payment)
        teacher = Teacher(email=payment.email, password_hash=generate_password_hash(password, method=HASH),
                          expires_at=now + timedelta(days=PLAN_DAYS))
        db.session.add(teacher)
    payment.created_account = password is not None
    teacher.plan, teacher.quiz_limit, teacher.quizzes_used = payment.plan, PLANS[payment.plan]["quizzes"], 0
    db.session.commit()
    until = teacher.expires_at.strftime("%d %B %Y")
    text = f"Your payment is confirmed. Your {payment.plan} plan runs until {until}.\n\n"
    text += f"Sign in: {request.url_root}admin\nEmail: {teacher.email}\n"
    text += (f"First password: {password}\n\nYou will be asked to choose your own when you sign in."
             if password else "Use the password you already have.")
    emailed = mailer.send(teacher.email, "Your QuizFlow account is ready", text)
    return ok(email=teacher.email, password=password, emailed=emailed)


@bp.post("/studio/payments/<int:payment_id>/reject")
@admin_required
def reject(payment_id):
    reason = text_field(body(), "reason", "The reason", 500, required=False) or NOT_FOUND
    payment = _claim(payment_id, "rejected", reason)
    db.session.commit()
    emailed = mailer.send(payment.email, "We could not confirm your QuizFlow payment",
                          f"Transaction {payment.trx_id} was not confirmed.\n{reason}\n\n"
                          f"Check the details and send them again: {request.url_root}pay?plan={payment.plan}")
    return ok(emailed=emailed)


@bp.get("/studio/teachers")
@admin_required
def list_teachers():
    return ok(teachers=[{"id": t.id, "email": t.email, "plan": t.plan, "used": t.quizzes_used,
                         "limit": t.quiz_limit, "expiresAt": iso(t.expires_at), "active": t.is_active}
                        for t in Teacher.query.order_by(Teacher.id.desc())])


def _teacher(teacher_id):
    teacher = db.session.get(Teacher, teacher_id)
    if not teacher:
        raise ApiError("Teacher not found.", 404)
    return teacher


@bp.post("/studio/teachers/<int:teacher_id>/active")
@admin_required
def set_active(teacher_id):
    teacher = _teacher(teacher_id)
    teacher.is_active = body().get("active") is True
    db.session.commit()
    return ok(active=teacher.is_active)


@bp.post("/studio/teachers/<int:teacher_id>/reset-password")
@admin_required
def reset_password(teacher_id):
    teacher = _teacher(teacher_id)
    password = secrets.token_urlsafe(12)
    teacher.password_hash = generate_password_hash(password, method=HASH)
    teacher.must_change_password = True
    teacher.session_version += 1
    db.session.commit()
    return ok(email=teacher.email, password=password)

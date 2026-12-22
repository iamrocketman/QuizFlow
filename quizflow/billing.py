"""Teacher plans, paid by bKash and approved by an admin."""
import base64
import binascii
import os
import secrets
from datetime import timedelta

from flask import Blueprint, Response, request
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
IMAGE_TYPES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))


def bkash_number():
    return os.getenv("BKASH_NUMBER", "01759954385")


@bp.post("/payments")
def submit_payment():
    key = client_key("payment")
    check_rate(key, 8, 60)
    record_rate(key)
    data = body()
    email = email_field(data)
    trx_id = text_field(data, "trxId", "Transaction ID", 50).upper()
    if not trx_id.isalnum() or len(trx_id) < 6:
        raise ApiError("Enter the transaction ID exactly as bKash shows it.")
    plan = PLANS.get(str(data.get("plan")))
    if not plan:
        raise ApiError("Choose a plan.")
    raw = data.get("screenshot") if isinstance(data.get("screenshot"), str) else ""
    try:
        image = base64.b64decode(raw.split(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError):
        image = b""
    kind = next((mime for magic, mime in IMAGE_TYPES if image.startswith(magic)), None)
    if not kind:
        raise ApiError("Add a PNG or JPG screenshot of the payment.")
    db.session.add(PaymentRequest(email=email, trx_id=trx_id, plan=data["plan"], amount=plan["price"],
                                  screenshot=image, screenshot_type=kind))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ApiError("That transaction ID has already been submitted.", 409)
    mailer.notify_admin(f"QuizFlow payment to check: {trx_id}",
                        f"{email} paid {plan['price']} BDT for {data['plan']}.\nTransaction ID: {trx_id}")
    mailer.send(email, "We received your QuizFlow payment details",
                f"We are checking transaction {trx_id} for the {data['plan']} plan.\n"
                "Your sign-in details will arrive at this address once it is confirmed.")
    return ok()


@bp.get("/studio/payments")
@admin_required
def list_payments():
    rows = PaymentRequest.query.order_by(PaymentRequest.id.desc()).limit(300)
    return ok(payments=[{"id": p.id, "email": p.email, "trxId": p.trx_id, "plan": p.plan, "amount": p.amount,
                         "status": p.status, "reason": p.reason, "createdAt": iso(p.created_at)} for p in rows])


@bp.get("/studio/payments/<int:payment_id>/screenshot")
@admin_required
def screenshot(payment_id):
    payment = db.session.get(PaymentRequest, payment_id)
    if not payment or not payment.screenshot:
        raise ApiError("Screenshot not found.", 404)
    return Response(payment.screenshot, mimetype=payment.screenshot_type)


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
        password = secrets.token_urlsafe(12)
        teacher = Teacher(email=payment.email, password_hash=generate_password_hash(password, method=HASH),
                          expires_at=now + timedelta(days=PLAN_DAYS))
        db.session.add(teacher)
    teacher.plan, teacher.quiz_limit, teacher.quizzes_used = payment.plan, PLANS[payment.plan]["quizzes"], 0
    db.session.commit()
    until = teacher.expires_at.strftime("%d %B %Y")
    text = f"Your payment is confirmed. Your {payment.plan} plan runs until {until}.\n\n"
    text += f"Sign in: {request.url_root}admin\nEmail: {teacher.email}\n"
    if password:
        text += f"Temporary password: {password}\n\nYou will be asked to change it when you sign in."
    emailed = mailer.send(teacher.email, "Your QuizFlow account is ready", text)
    # Shown to the admin once, so they can pass it on if the email fails.
    return ok(email=teacher.email, password=password, emailed=emailed)


@bp.post("/studio/payments/<int:payment_id>/reject")
@admin_required
def reject(payment_id):
    reason = text_field(body(), "reason", "A reason", 500)
    payment = _claim(payment_id, "rejected", reason)
    db.session.commit()
    emailed = mailer.send(payment.email, "We could not confirm your QuizFlow payment",
                          f"Transaction {payment.trx_id} was not confirmed.\nReason: {reason}")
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

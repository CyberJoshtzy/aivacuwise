"""AiVacuwise: confirm a new account's email with a 6-digit code.

Flow for both sign-up pages (barangay official and City Hall):
  1. POST /register or /admin/register creates the account as "unverified" and emails a code.
     If the email cannot be sent, nothing is saved, so the person can simply try again.
  2. POST /signup/verify {email, code}  -> the account becomes "pending" (waiting for the
     City Hall IT Administrator). Only then can it be approved.
  3. POST /signup/resend {email}        -> a new code (once a minute).

Codes last 10 minutes, 5 wrong tries lock the code, and only a hash of the code is stored.
The code table is local to each server and is never synced.
"""

import hmac
import os
import re
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Session

import models
import password_reset
from database import Base, get_db

CODE_MINUTES = 10
MAX_ATTEMPTS = 5
RESEND_SECONDS = 60

router = APIRouter()


class EmailVerifyCode(Base):
    __tablename__ = "email_verify_codes"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    code_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    used_at = Column(DateTime, nullable=True)


try:
    from database import engine as _engine

    EmailVerifyCode.__table__.create(bind=_engine, checkfirst=True)
except Exception:  # noqa: S110
    pass


class VerifyIn(BaseModel):
    email: str
    code: str


class ResendIn(BaseModel):
    email: str


def email_ready():
    """True when this server can send email: a Brevo key, or Gmail SMTP settings."""
    if (os.getenv("BREVO_API_KEY") or "").strip() and (
        (os.getenv("BREVO_SENDER") or os.getenv("SMTP_USER") or "").strip()
    ):
        return True
    return bool(
        (os.getenv("SMTP_USER") or "").strip() and (os.getenv("SMTP_PASSWORD") or "").strip()
    )


def signup_info():
    """What the sign-up pages need to know before the form is filled in."""
    return {
        "email_ready": email_ready(),
        "local_url": (os.getenv("LOCAL_SERVER_URL") or "http://192.168.100.200:8000").rstrip("/"),
    }


def deliver(to_address, code):
    """Send the code. Tests replace this function."""
    password_reset.send_mail(
        to_address,
        "AiVacuwise email confirmation code",
        "Your AiVacuwise email confirmation code is %s. It expires in %d minutes.\n\n"
        "After you confirm, your account request goes to the City Hall IT Administrator "
        "for approval. If you did not sign up for AiVacuwise, ignore this message."
        % (code, CODE_MINUTES),
    )


def start(db, user):
    """Make a code for a new unverified account and email it. Raises if the email fails,
    so the caller's transaction (the new account) is not saved."""
    code = "%06d" % secrets.randbelow(1000000)
    now = datetime.utcnow()
    db.add(
        EmailVerifyCode(
            user_id=user.id,
            code_hash=password_reset._hash(code),
            created_at=now,
            expires_at=now + timedelta(minutes=CODE_MINUTES),
        )
    )
    db.flush()
    try:
        deliver(user.email, code)
    except Exception:
        db.rollback()  # do not keep an account whose code never reached the person
        raise


def _user(db, email):
    e = (email or "").strip().lower()
    if not e:
        return None
    return db.query(models.User).filter(func.lower(models.User.email) == e).first()


def _latest(db, user):
    return (
        db.query(EmailVerifyCode)
        .filter(EmailVerifyCode.user_id == user.id, EmailVerifyCode.used_at.is_(None))
        .order_by(EmailVerifyCode.id.desc())
        .first()
    )


@router.post("/signup/verify")
def verify(p: VerifyIn, db: Session = Depends(get_db)):
    user = _user(db, p.email)
    code = re.sub(r"\D", "", p.code or "")
    bad = HTTPException(status_code=400, detail="The code is not correct.")
    if user is None or len(code) != 6:
        raise bad
    status = user.account_status or "active"
    if status != "unverified":
        return {"status": status, "email": user.email, "already": True}
    row = _latest(db, user)
    if row is None or row.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="The code has expired. Request a new one.")
    if row.attempts >= MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Too many wrong tries. Request a new code.")
    if not hmac.compare_digest(row.code_hash, password_reset._hash(code)):
        row.attempts += 1
        db.commit()
        left = MAX_ATTEMPTS - row.attempts
        raise HTTPException(
            status_code=400,
            detail="The code is not correct. %d tries left." % left
            if left
            else "Too many wrong tries. Request a new code.",
        )
    row.used_at = datetime.utcnow()
    user.account_status = "pending"
    db.commit()
    return {"status": "pending", "email": user.email}


@router.post("/signup/resend")
def resend(p: ResendIn, db: Session = Depends(get_db)):
    user = _user(db, p.email)
    if user is None or (user.account_status or "active") != "unverified":
        # Same answer either way, so this cannot be used to check which emails have accounts.
        return {"sent_to": password_reset.mask_email((p.email or "").strip().lower())}
    row = _latest(db, user)
    if row is not None:
        wait = RESEND_SECONDS - (datetime.utcnow() - row.created_at).total_seconds()
        if wait > 0:
            raise HTTPException(
                status_code=429,
                detail="Please wait %d seconds before asking again." % int(wait + 1),
            )
        row.used_at = datetime.utcnow()  # the old code stops working
    start(db, user)
    db.commit()
    return {"sent_to": password_reset.mask_email(user.email)}

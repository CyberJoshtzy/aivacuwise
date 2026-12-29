"""AiVacuwise: GSM SMS Alert Sender.

The laptop server keeps a queue of text messages. An ESP32 with a GSM module (A7670 / SIM7600 / SIM800L)
asks the server for the next message over the local Wi-Fi, sends it as a normal SMS through its SIM card,
and reports back. Works without internet; only cellular signal is needed.

Messages are queued automatically when:
  - an evacuation starts      -> every registered resident of that barangay with a mobile number
  - a resident checks in      -> the head of the family (or the resident) gets a confirmation
  - an evacuation is finished -> "safe to return" notice to the barangay's residents

Endpoints
  ESP32 (header X-SMS-Key: <SMS_DEVICE_KEY from .env>)
    GET  /sms/device/next            next queued message, or 204 if none
    POST /sms/device/{id}/result     {"ok": true} or {"ok": false, "error": "..."}
  Dashboard (signed-in users)
    GET  /sms/log                    recent messages (official: own barangay; City Admin: all)
    POST /sms/test                   {"phone": "0917..."} queue a test message
    GET  /sms/status                 queue counts and when the ESP32 last checked in

.env settings
  SMS_ENABLED=1                      only the barangay laptop server should send (leave unset on the cloud hub)
  SMS_DEVICE_KEY=<long random text>  same value is typed into the ESP32 code
"""

import os
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Integer, String, event, or_
from sqlalchemy.orm import Session

import auth
import models
from database import Base, SessionLocal, get_db

router = APIRouter()
ENABLED = (os.getenv("SMS_ENABLED") or "").strip() in ("1", "true", "yes")
_last_seen = {"at": None}


class SmsMessage(Base):
    __tablename__ = "sms_messages"
    id = Column(Integer, primary_key=True)
    phone = Column(String, nullable=False)
    body = Column(String, nullable=False)
    kind = Column(
        String, nullable=False, default="manual"
    )  # evacuation_start, checkin, evacuation_end, test
    barangay_id = Column(Integer, nullable=True, index=True)
    status = Column(
        String, nullable=False, default="queued", index=True
    )  # queued, sending, sent, failed
    attempts = Column(Integer, nullable=False, default=0)
    error = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    sent_at = Column(DateTime, nullable=True)


try:
    from database import engine as _engine

    SmsMessage.__table__.create(_engine, checkfirst=True)
except Exception as exc:
    print("sms: could not create sms_messages table:", exc)


# ---------- helpers ----------
def normalize(num: str | None) -> str | None:
    """0917 123 4567 / 63917... / +63917... -> +639171234567. Returns None if not a PH mobile number."""
    d = re.sub(r"\D", "", num or "")
    if d.startswith("63") and len(d) == 12:
        d = "0" + d[2:]
    if len(d) == 10 and d.startswith("9"):
        d = "0" + d
    return "+63" + d[1:] if len(d) == 11 and d.startswith("09") else None


def _first(name):
    return (name or "").strip().split(" ")[0] or "Ka-barangay"


def _local(dt):
    return (
        (dt + timedelta(hours=8)).strftime("%I:%M %p").lstrip("0")
    )  # stored in UTC, shown in PH time


def _queue(db, phone, body, kind, barangay_id=None):
    p = normalize(phone)
    if not p:
        return False
    db.add(SmsMessage(phone=p, body=body[:400], kind=kind, barangay_id=barangay_id))
    return True


# ---------- automatic messages (listen for new incidents and check-ins) ----------
@event.listens_for(Session, "after_flush")
def _collect(session, ctx):
    if not ENABLED:
        return
    jobs = session.info.setdefault("sms_jobs", [])
    for obj in session.new:
        t = getattr(obj, "__tablename__", "")
        if t == "incidents":
            jobs.append(("start", obj.id, getattr(obj, "sms_message", None)))
        elif t == "checkin_records" and obj.event_type == "check_in":
            jobs.append(("checkin", obj.id, None))
    for obj in session.dirty:
        if (
            getattr(obj, "__tablename__", "") == "incidents"
            and obj.ended_at is not None
            and getattr(obj, "finished", False)
        ):
            if not any(j[0] == "end" and j[1] == obj.id for j in jobs):
                jobs.append(("end", obj.id, None))


@event.listens_for(Session, "after_commit")
def _send_jobs(session):
    jobs = session.info.pop("sms_jobs", None)
    if not jobs:
        return
    db = SessionLocal()
    try:
        for kind, oid, custom in jobs:
            try:
                _build(db, kind, oid, custom)
            except Exception as exc:
                print("sms: could not queue", kind, oid, exc)
        db.commit()
    finally:
        db.close()


@event.listens_for(Session, "after_rollback")
def _drop_jobs(session):
    session.info.pop("sms_jobs", None)


def _residents(db, brgy_id):
    return db.query(models.Evacuee).filter(models.Evacuee.registered_barangay_id == brgy_id).all()


def clean_message(text, limit=400):
    """One line of text, extra spaces removed, cut to the SMS length the device handles."""
    return " ".join((text or "").split())[:limit]


def _build(db, kind, oid, custom=None):
    Incident = models.Incident
    if kind in ("start", "end"):
        i = db.get(Incident, oid)
        if not i:
            return
        brgy = db.get(models.Barangay, i.barangay_id)
        center = (
            db.get(models.EvacuationCenter, i.evacuation_center_id)
            if i.evacuation_center_id
            else None
        )
        where = center.name if center else "pinakamalapit na evacuation center"
        if center is not None and (center.address or "").strip():
            where += " (" + center.address.strip() + ")"
        seen = set()
        for e in _residents(db, i.barangay_id):
            p = normalize(e.contact_number)
            if not p or p in seen:
                continue
            seen.add(p)
            if kind == "start" and clean_message(custom):
                body = clean_message(custom)
            elif kind == "start":
                body = (
                    "AiVacuwise - {b}: May {d} evacuation. BUKAS na po ang evacuation center: {w}. "
                    "Lumikas na po roon. Dalhin ang ID, gamot at tubig. Humarap sa camera pagpasok."
                ).format(b=brgy.name if brgy else "Barangay", d=i.disaster_type, w=where)
            else:
                body = (
                    "AiVacuwise - {b}: Tapos na po ang evacuation. Ligtas nang umuwi. "
                    "Mag-ingat po sa pag-uwi."
                ).format(b=brgy.name if brgy else "Barangay")
            _queue(db, p, body, "evacuation_" + kind, i.barangay_id)
    elif kind == "checkin":
        c = db.get(models.CheckinRecord, oid)
        if not c:
            return
        e = db.get(models.Evacuee, c.evacuee_id)
        center = db.get(models.EvacuationCenter, c.evacuation_center_id)
        if not e:
            return
        to = e.contact_number
        if e.household_id:
            h = db.get(models.Household, e.household_id)
            head = (
                db.get(models.Evacuee, h.head_of_family_evacuee_id)
                if h and h.head_of_family_evacuee_id
                else None
            )
            if head and normalize(head.contact_number):
                to = head.contact_number
        place = center.name if center else "evacuation center"
        if (
            center and center.barangay_id != e.registered_barangay_id
        ):  # evacuated to another barangay
            cb = db.get(models.Barangay, center.barangay_id)
            if cb:
                place += " (" + cb.name + ")"
        when = _local(c.timestamp or datetime.utcnow())
        body = f"AiVacuwise: Si {e.full_name} ay nakarating na sa {place}, {when}. Ligtas po siya."
        _queue(db, to, body, "checkin", e.registered_barangay_id)


# ---------- ESP32 endpoints ----------
def _device(key: str | None):
    expected = (os.getenv("SMS_DEVICE_KEY") or "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="SMS_DEVICE_KEY is not set on this server.")
    if (key or "").strip() != expected:
        raise HTTPException(status_code=401, detail="Wrong SMS device key.")
    _last_seen["at"] = datetime.utcnow()


@router.get("/sms/device/next")
def device_next(x_sms_key: str | None = Header(None), db: Session = Depends(get_db)):
    _device(x_sms_key)
    # a message stuck in "sending" for 2 minutes (ESP32 restarted) goes back to the queue
    stale = datetime.utcnow() - timedelta(minutes=2)
    db.query(SmsMessage).filter(SmsMessage.status == "sending", SmsMessage.sent_at < stale).update(
        {"status": "queued"}
    )
    urgent = ["evacuation_start", "evacuation_resend", "announcement"]
    for _ in range(5):  # a second SMS device may take the same message at the same moment
        m = (
            db.query(SmsMessage)
            .filter(SmsMessage.status == "queued")
            .order_by(SmsMessage.kind.notin_(urgent), SmsMessage.id)
            .first()
        )  # evacuation alerts and announcements first
        if not m:
            db.commit()
            return Response(status_code=204)
        taken = (
            db.query(SmsMessage)
            .filter(SmsMessage.id == m.id, SmsMessage.status == "queued")
            .update(
                {
                    "status": "sending",
                    "attempts": SmsMessage.attempts + 1,
                    "sent_at": datetime.utcnow(),
                },
                synchronize_session=False,
            )
        )
        db.commit()
        if taken:
            return {"id": m.id, "phone": m.phone, "body": m.body}
    return Response(status_code=204)


class Result(BaseModel):
    ok: bool
    error: str | None = None


@router.post("/sms/device/{mid}/result")
def device_result(
    mid: int, r: Result, x_sms_key: str | None = Header(None), db: Session = Depends(get_db)
):
    _device(x_sms_key)
    m = db.get(SmsMessage, mid)
    if not m:
        raise HTTPException(status_code=404, detail="Message not found.")
    if r.ok:
        m.status, m.sent_at, m.error = "sent", datetime.utcnow(), None
    else:
        m.error = (r.error or "send failed")[:200]
        m.status = "queued" if m.attempts < 3 else "failed"  # retry up to 3 times
    db.commit()
    return {"id": m.id, "status": m.status}


# ---------- dashboard endpoints ----------
def _is_city(u):
    return (u.role.value if hasattr(u.role, "value") else u.role) == "city_admin"


@router.get("/sms/log")
def sms_log(limit: int = 100, user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    q = db.query(SmsMessage)
    if not _is_city(user):
        q = q.filter(SmsMessage.barangay_id == user.barangay_id)
    rows = q.order_by(SmsMessage.id.desc()).limit(min(limit, 500)).all()
    return [
        {
            "id": m.id,
            "phone": m.phone[:-4] + "****",
            "body": m.body,
            "kind": m.kind,
            "status": m.status,
            "attempts": m.attempts,
            "error": m.error,
            "created_at": m.created_at.isoformat() + "Z",
            "sent_at": m.sent_at.isoformat() + "Z" if m.sent_at else None,
        }
        for m in rows
    ]


@router.get("/sms/status")
def sms_status(user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    base = db.query(SmsMessage)
    if not _is_city(user):
        base = base.filter(SmsMessage.barangay_id == user.barangay_id)
    counts = {
        s: base.filter(SmsMessage.status == s).count()
        for s in ("queued", "sending", "sent", "failed")
    }
    seen = _last_seen["at"]
    return {
        "enabled": ENABLED,
        "key_set": bool((os.getenv("SMS_DEVICE_KEY") or "").strip()),
        "counts": counts,
        "device_online": bool(seen and datetime.utcnow() - seen < timedelta(seconds=30)),
        "device_last_seen": seen.isoformat() + "Z" if seen else None,
    }


def _own(user, m):
    """Barangay officials may only touch their own barangay's messages."""
    if m is None:
        raise HTTPException(status_code=404, detail="Message not found.")
    if not _is_city(user) and m.barangay_id != user.barangay_id:
        raise HTTPException(status_code=403, detail="This message belongs to another barangay.")
    return m


@router.post("/sms/{mid}/retry")
def sms_retry(mid: int, user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    m = _own(user, db.get(SmsMessage, mid))
    if m.status != "failed":
        raise HTTPException(status_code=409, detail="Only failed messages can be sent again.")
    m.status, m.attempts, m.error, m.sent_at = "queued", 0, None, None
    db.commit()
    return {"id": m.id, "status": m.status}


@router.post("/sms/{mid}/cancel")
def sms_cancel(mid: int, user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    m = _own(user, db.get(SmsMessage, mid))
    if m.status not in ("queued", "sending"):
        raise HTTPException(
            status_code=409, detail="Only messages that are still waiting can be cancelled."
        )
    m.status, m.error = "failed", "Cancelled by " + (user.username or "staff")
    db.commit()
    return {"id": m.id, "status": m.status}


@router.post("/sms/retry-failed")
def sms_retry_failed(user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    """Send again every message that failed in the last 24 hours (not ones staff cancelled)."""
    q = db.query(SmsMessage).filter(
        SmsMessage.status == "failed",
        SmsMessage.created_at >= datetime.utcnow() - timedelta(hours=24),
        or_(SmsMessage.error.is_(None), ~SmsMessage.error.like("Cancelled%")),
    )
    if not _is_city(user):
        q = q.filter(SmsMessage.barangay_id == user.barangay_id)
    n = 0
    for m in q.all():
        m.status, m.attempts, m.error, m.sent_at = "queued", 0, None, None
        n += 1
    db.commit()
    return {"queued": n}


@router.post("/sms/cancel-waiting")
def sms_cancel_waiting(user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    q = db.query(SmsMessage).filter(SmsMessage.status.in_(["queued", "sending"]))
    if not _is_city(user):
        q = q.filter(SmsMessage.barangay_id == user.barangay_id)
    n = 0
    for m in q.all():
        m.status, m.error = "failed", "Cancelled by " + (user.username or "staff")
        n += 1
    db.commit()
    return {"cancelled": n}


class TestIn(BaseModel):
    phone: str


@router.post("/sms/test")
def sms_test(p: TestIn, user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    if not _queue(
        db,
        p.phone,
        "AiVacuwise: Test message. Gumagana ang SMS alert sender.",
        "test",
        user.barangay_id,
    ):
        raise HTTPException(
            status_code=422, detail="Enter a valid Philippine mobile number, e.g. 0917 123 4567."
        )
    db.commit()
    return {"queued": True}


# ---------- Live Evacuation page: status for one barangay and "send again" ----------
def _brgy_for(user, barangay_id):
    if _is_city(user):
        return barangay_id
    return user.barangay_id


def _active_incident(db, brgy_id):
    I = models.Incident  # noqa: E741
    return (
        db.query(I)
        .filter(I.barangay_id == brgy_id, I.ended_at.is_(None))
        .order_by(I.id.desc())
        .first()
    )


def _inside_ids(db, brgy_id):
    """Residents whose latest record is a check-in (they are inside a center now)."""
    CR = models.CheckinRecord
    ids = set()
    for e in _residents(db, brgy_id):
        last = db.query(CR).filter(CR.evacuee_id == e.id).order_by(CR.id.desc()).first()
        if last is not None and last.event_type == "check_in":
            ids.add(e.id)
    return ids


class AnnounceIn(BaseModel):
    message: str
    barangay_id: int | None = None


@router.post("/sms/announce")
def sms_announce(p: AnnounceIn, user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    """Send the barangay's own message to every resident with a registered mobile number."""
    b = _brgy_for(user, p.barangay_id)
    if not b:
        raise HTTPException(status_code=422, detail="Choose a barangay.")
    body = clean_message(p.message)
    if len(body) < 5:
        raise HTTPException(status_code=422, detail="Type the message to send to residents.")
    recent = (
        db.query(SmsMessage)
        .filter(
            SmsMessage.barangay_id == b,
            SmsMessage.kind == "announcement",
            SmsMessage.created_at >= datetime.utcnow() - timedelta(minutes=2),
        )
        .first()
    )
    if recent:
        raise HTTPException(
            status_code=429,
            detail="An announcement was just sent. Wait 2 minutes before sending again.",
        )
    seen = set()
    for e in _residents(db, b):
        ph = normalize(e.contact_number)
        if ph and ph not in seen:
            seen.add(ph)
            db.add(SmsMessage(phone=ph, body=body, kind="announcement", barangay_id=b))
    db.commit()
    return {"queued": len(seen), "message": body}


@router.get("/sms/barangay-status")
def sms_barangay_status(
    barangay_id: int | None = None,
    user=Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    b = _brgy_for(user, barangay_id)
    i = _active_incident(db, b) if b else None
    q = db.query(SmsMessage).filter(SmsMessage.barangay_id == b)
    # Counts cover the running evacuation, or else the most recent one, so old test
    # messages from earlier days do not pile up in "Failed".
    scope = i
    if scope is None and b:
        I = models.Incident  # noqa: E741
        scope = db.query(I).filter(I.barangay_id == b).order_by(I.id.desc()).first()
    if scope is not None:
        q = q.filter(SmsMessage.created_at >= scope.started_at)
        if i is None and scope.ended_at is not None:
            q = q.filter(SmsMessage.created_at <= scope.ended_at + timedelta(minutes=30))
    rows = q.all()
    counts = {
        s: len([m for m in rows if m.status == s]) for s in ("queued", "sending", "sent", "failed")
    }
    people = _residents(db, b) if b else []
    with_number = len({normalize(e.contact_number) for e in people if normalize(e.contact_number)})
    missing = [
        {
            "id": e.id,
            "full_name": e.full_name,
            "contact_number": e.contact_number,
            "reason": "invalid" if (e.contact_number or "").strip() else "none",
        }
        for e in people
        if not normalize(e.contact_number)
    ]
    last = max((m.sent_at for m in rows if m.status == "sent" and m.sent_at), default=None)
    seen = _last_seen["at"]
    return {
        "enabled": ENABLED,
        "active": i is not None,
        "scope": "active" if i is not None else ("last" if scope is not None else "all"),
        "scope_started": scope.started_at.isoformat() + "Z" if scope is not None else None,
        "counts": counts,
        "total": len(rows),
        "with_number": with_number,
        "residents_total": len(people),
        "can_text": len(people) - len(missing),
        "missing": missing,
        "last_sent": last.isoformat() + "Z" if last else None,
        "device_online": bool(seen and datetime.utcnow() - seen < timedelta(seconds=30)),
    }


class ResendIn(BaseModel):
    target: str = "not_evacuated"  # not_evacuated | all
    message: str | None = None
    barangay_id: int | None = None


@router.post("/sms/resend")
def sms_resend(p: ResendIn, user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    b = _brgy_for(user, p.barangay_id)
    if not b:
        raise HTTPException(status_code=422, detail="Choose a barangay.")
    i = _active_incident(db, b)
    if i is None:
        raise HTTPException(
            status_code=409,
            detail="Start an evacuation first. Alerts can be sent again only while an evacuation is running.",
        )
    recent = (
        db.query(SmsMessage)
        .filter(
            SmsMessage.barangay_id == b,
            SmsMessage.kind == "evacuation_resend",
            SmsMessage.created_at >= datetime.utcnow() - timedelta(minutes=2),
        )
        .first()
    )
    if recent:
        raise HTTPException(
            status_code=429, detail="An alert was just sent. Wait 2 minutes before sending again."
        )
    brgy = db.get(models.Barangay, b)
    center = (
        db.get(models.EvacuationCenter, i.evacuation_center_id) if i.evacuation_center_id else None
    )
    body = clean_message(p.message)
    if not body:
        body = (
            "PAALALA - AiVacuwise, {b}: Patuloy po ang {d} evacuation. Kung hindi pa kayo nakalilikas, "
            "pumunta na po sa {w}. Humarap sa camera pagpasok."
        ).format(
            b=brgy.name if brgy else "Barangay",
            d=i.disaster_type,
            w=center.name if center else "pinakamalapit na evacuation center",
        )
    inside = _inside_ids(db, b) if p.target == "not_evacuated" else set()
    by_phone = {}
    for e in _residents(db, b):
        ph = normalize(e.contact_number)
        if not ph:
            continue
        by_phone.setdefault(ph, []).append(e.id)
    n = 0
    for ph, ids in by_phone.items():
        if p.target == "not_evacuated" and all(x in inside for x in ids):
            continue  # everyone using this number is already inside a center
        db.add(SmsMessage(phone=ph, body=body, kind="evacuation_resend", barangay_id=b))
        n += 1
    db.commit()
    return {"queued": n, "target": p.target, "message": body}

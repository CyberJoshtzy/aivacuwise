"""AiVacuwise: one quick health check for the start-up script.

GET /health/devices answers only requests from the laptop itself (127.0.0.1), so no sign-in
is needed. It reports the database, internet, cloud sync, the cameras on the Raspberry Pi
(from their heartbeats) and the ESP32 SMS sender, as plain on/off values with no personal data.
start_aivacuwise.sh reads it to print a checklist.
"""

import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text

import camera_status
import database
import models
import sms
import system_mode

router = APIRouter()

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


@router.get("/health/devices")
def health_devices(request: Request):
    host = request.client.host if request.client else ""
    # A request that came through a proxy (for example the online website) is never local.
    if host not in LOCAL_HOSTS or request.headers.get("x-forwarded-for"):
        raise HTTPException(status_code=403, detail="Only available on the laptop server.")

    db_ok, waiting, last_sync = False, None, None
    db = database.SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
        waiting = sum(
            db.query(cls).filter(cls.sync_dirty.is_(True)).count() for cls in models.SYNCED_MODELS
        )
        st = db.get(models.SyncState, "last_pull_at")
        last_sync = st.value if st else None
    except Exception as exc:  # reported as database: false
        logging.getLogger("aivacuwise").warning("Health check: database not ready (%s)", exc)
    finally:
        db.close()

    now = datetime.now(UTC)
    cameras = [
        {
            "center_id": cid,
            "kind": kind,
            "online": (now - info["at"]).total_seconds() < camera_status.ONLINE_SECONDS,
        }
        for (cid, kind), info in sorted(camera_status._last_seen.items())
    ]
    seen = sms._last_seen.get("at")
    sms_online = bool(seen and datetime.utcnow() - seen < timedelta(seconds=30))

    return {
        "server": True,
        "database": db_ok,
        "internet": system_mode.internet_online(),
        "sync_waiting": waiting,
        "last_sync_at": last_sync,
        "cameras": cameras,
        "sms_device_online": sms_online,
    }

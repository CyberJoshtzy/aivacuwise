"""Online / offline mode for the sidebar badge.

The barangay server always works the same way: every page, the entrance camera, check-ins,
evacuations, relief records and SMS alerts run on this laptop and its local Wi-Fi. Internet only
adds the extras: cloud sync with City Hall and other barangays, the online website, and
password reset by email. This endpoint says which of the two modes the server is in now, so
staff know the extras are paused, not broken.
"""

import os
import socket
import time
from urllib.parse import urlparse

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

import auth
import models
from database import get_db

router = APIRouter(tags=["system"])

_cache = {"at": 0.0, "online": False}
CHECK_EVERY = 20  # seconds between internet checks


def _targets():
    hub = (os.getenv("HUB_URL") or "").strip()
    out = []
    if hub:
        u = urlparse(hub)
        if u.hostname:
            out.append((u.hostname, u.port or (443 if u.scheme == "https" else 80)))
    out += [("1.1.1.1", 53), ("8.8.8.8", 53)]
    return out


def internet_online():
    """True when the internet (or the cloud hub) answers; checked at most every 20 s."""
    now = time.time()
    if now - _cache["at"] < CHECK_EVERY:
        return _cache["online"]
    ok = False
    for host, port in _targets():
        try:
            with socket.create_connection((host, port), timeout=1.5):
                ok = True
                break
        except OSError:
            continue
    _cache.update(at=now, online=ok)
    return ok


@router.get("/system/mode")
def system_mode(db: Session = Depends(get_db), user=Depends(auth.get_current_user)):
    st = {r.key: r.value for r in db.query(models.SyncState).all()}
    waiting = sum(
        db.query(cls).filter(cls.sync_dirty.is_(True)).count() for cls in models.SYNCED_MODELS
    )
    online = internet_online()
    return {
        "online": online,
        "mode": "online" if online else "offline",
        "sync_configured": bool(st.get("last_pull_at")),
        "last_sync_at": st.get("last_pull_at"),
        "waiting": waiting,
        "works_offline": [
            "Sign-in",
            "Pre-registration",
            "Entrance camera check-in",
            "Live Evacuation",
            "Dashboards",
            "Relief records",
            "SMS alerts (cellular network)",
        ],
        "needs_internet": ["Cloud sync", "Online website", "Password reset by email"],
    }

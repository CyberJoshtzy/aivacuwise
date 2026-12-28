"""Changes the two test accounts' emails from @bilislikas.local to @aivacuwise.local.

Run on the laptop server:   cd ~/aivacuwise && venv/bin/python set_aivacuwise_emails.py
Passwords and usernames stay the same. Safe to run more than once.
The change is marked for cloud sync, so the online website gets it on the next sync.
"""

import admin_auth  # noqa: F401  (makes sure the account columns exist)
import models
from database import SessionLocal

CHANGES = {
    "cityadmin@bilislikas.local": "cityadmin@aivacuwise.local",
    "brgytest@bilislikas.local": "brgytest@aivacuwise.local",
}

db = SessionLocal()
for old, new in CHANGES.items():
    if db.query(models.User).filter(models.User.email == new).first():
        print("Already done: " + new)
        continue
    u = db.query(models.User).filter(models.User.email == old).first()
    if u is None:
        print("Not found: " + old + " (nothing changed)")
        continue
    u.email = new
    print("Changed: " + old + "  ->  " + new)
db.commit()
db.close()

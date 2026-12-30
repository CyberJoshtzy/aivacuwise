"""Sign-up security: email confirmation code, IT-Admin-only approval, and separate portals."""

import auth
import models

BRGY = {
    "barangay_name": "Barangay 901",
    "district": "Tondo I",
    "designation": "Barangay Secretary",
    "employee_id": "EMP-901",
    "full_name": "Liza Ramos",
    "email": "Liza.Ramos@Example.com",
    "mobile_number": "09171112222",
    "password": "Evacuate2026",
}
CITY = {
    "first_name": "Mark",
    "last_name": "Uy",
    "email": "mark.uy@example.com",
    "position": "cdrrmo_staff",
    "office": "cdrrmo",
    "employee_id": "CH-77",
    "mobile_number": "09173334444",
    "password": "Evacuate2026",
}


def _user(db_session, email):
    db_session.expire_all()
    return db_session.query(models.User).filter(models.User.email == email).first()


def _login(client, email, portal=None):
    url = "/login" + ("?portal=" + portal if portal else "")
    return client.post(url, data={"username": email, "password": "Evacuate2026"})


def test_sign_up_sends_code_and_waits_for_it(client, db_session, email_codes):
    r = client.post("/register", json=BRGY)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "unverified" and r.json()["sent_to"].endswith("@example.com")
    email = "liza.ramos@example.com"
    assert len(email_codes[email]) == 6
    assert _user(db_session, email).account_status == "unverified"

    # Cannot be approved before the email is confirmed.
    uid = _user(db_session, email).id
    r = client.post(f"/admin/users/{uid}/approve")
    assert r.status_code == 409 and "confirmed" in r.json()["detail"]

    # Wrong code, then the right one.
    bad = "000000" if email_codes[email] != "000000" else "111111"
    assert client.post("/signup/verify", json={"email": email, "code": bad}).status_code == 400
    r = client.post("/signup/verify", json={"email": email, "code": email_codes[email]})
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert "waiting for approval" in _login(client, email, "barangay").json()["detail"]

    assert client.post(f"/admin/users/{uid}/approve").status_code == 200
    assert _login(client, email, "barangay").status_code == 200


def test_email_failure_saves_nothing(client, db_session, monkeypatch):
    from fastapi import HTTPException

    import email_verify

    def boom(to, code):
        raise HTTPException(status_code=502, detail="The email could not be sent.")

    monkeypatch.setattr(email_verify, "deliver", boom)
    assert client.post("/admin/register", json=CITY).status_code == 502
    assert _user(db_session, CITY["email"]) is None


def test_resend_waits_a_minute(client, email_codes):
    assert client.post("/admin/register", json=CITY).status_code == 201
    r = client.post("/signup/resend", json={"email": CITY["email"]})
    assert r.status_code == 429


def _make(db_session, email, role, status="pending", superuser=False):
    u = models.User(
        username=email,
        email=email,
        password_hash=auth.get_password_hash("Evacuate2026"),
        role=role,
        account_status=status,
        is_superuser=superuser,
    )
    db_session.add(u)
    db_session.commit()
    return u


def test_only_it_admin_approves(client, db_session):
    _make(db_session, "boss@example.com", "city_admin", "active", superuser=True)
    pending = _make(db_session, "new@example.com", "barangay_official")
    token = _login(client, "boss@example.com", "city").json()["access_token"]
    h = {"Authorization": "Bearer " + token}
    # A System Administrator who is not the IT Administrator cannot approve or activate.
    assert client.post(f"/admin/users/{pending.id}/approve", headers=h).status_code == 403
    assert client.post(f"/admin/users/{pending.id}/enable", headers=h).status_code == 403
    assert (
        client.post(
            "/admin/users",
            headers=h,
            json={"username": "x", "password": "Evacuate2026", "role": "city_admin"},
        ).status_code
        == 403
    )
    # Even the IT Administrator cannot skip Approve by using Activate on a pending account.
    assert client.post(f"/admin/users/{pending.id}/enable").status_code == 409
    assert client.post(f"/admin/users/{pending.id}/approve").status_code == 200


def test_portals_are_separate(client, db_session):
    _make(db_session, "brgy@example.com", "barangay_official", "active")
    _make(db_session, "hall@example.com", "city_admin", "active")
    r = _login(client, "brgy@example.com", "city")
    assert r.status_code == 403 and "Barangay sign-in page" in r.json()["detail"]
    r = _login(client, "hall@example.com", "barangay")
    assert r.status_code == 403 and "City Hall sign-in page" in r.json()["detail"]
    assert _login(client, "brgy@example.com", "barangay").status_code == 200
    assert _login(client, "hall@example.com", "city").status_code == 200


def test_sign_up_pages_know_if_email_works(client, monkeypatch):
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    for url in ("/register/config", "/admin/register/config"):
        d = client.get(url).json()
        assert d["email_ready"] is False and d["local_url"].startswith("http://")
    monkeypatch.setenv("SMTP_USER", "x@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "abcd")
    assert client.get("/register/config").json()["email_ready"] is True

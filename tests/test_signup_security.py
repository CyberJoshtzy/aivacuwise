"""Sign-up security: IT-Admin-only approval and separate portals."""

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


def test_sign_up_waits_for_it_admin(client, db_session):
    r = client.post("/register", json=BRGY)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "pending"
    email = "liza.ramos@example.com"
    assert "waiting for approval" in _login(client, email, "barangay").json()["detail"]
    uid = _user(db_session, email).id
    assert client.post(f"/admin/users/{uid}/approve").status_code == 200
    assert _login(client, email, "barangay").status_code == 200

    r = client.post("/admin/register", json=CITY)
    assert r.status_code == 201 and r.json()["status"] == "pending"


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

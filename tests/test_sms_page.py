"""SMS Alerts page endpoints: status, test message, retry, cancel."""

import sms


def _add(db_session, barangay_id, status="queued", phone="+639170000001"):
    m = sms.SmsMessage(
        phone=phone, body="Hello", kind="test", barangay_id=barangay_id, status=status
    )
    db_session.add(m)
    db_session.commit()
    return m.id


def test_test_message_is_queued_and_logged(client, staff_headers):
    r = client.post("/sms/test", json={"phone": "0917 000 0001"}, headers=staff_headers)
    assert r.status_code == 200, r.text
    log = client.get("/sms/log", headers=staff_headers).json()
    assert log[0]["kind"] == "test" and log[0]["status"] == "queued"
    assert log[0]["phone"].endswith("****")


def test_bad_number_is_rejected(client, staff_headers):
    r = client.post("/sms/test", json={"phone": "12345"}, headers=staff_headers)
    assert r.status_code == 422


def test_status_counts_only_own_barangay(client, staff_headers, db_session, barangay):
    _add(db_session, barangay["id"], "sent")
    _add(db_session, barangay["id"] + 999, "sent")
    s = client.get("/sms/status", headers=staff_headers).json()
    assert s["counts"]["sent"] == 1
    assert "key_set" in s


def test_retry_failed_message(client, staff_headers, db_session, barangay):
    mid = _add(db_session, barangay["id"], "failed")
    r = client.post(f"/sms/{mid}/retry", headers=staff_headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "queued"
    again = client.post(f"/sms/{mid}/retry", headers=staff_headers)
    assert again.status_code == 409


def test_cancel_and_cancel_all(client, staff_headers, db_session, barangay):
    a = _add(db_session, barangay["id"], "queued")
    _add(db_session, barangay["id"], "queued")
    other = _add(db_session, barangay["id"] + 999, "queued")
    r = client.post(f"/sms/{a}/cancel", headers=staff_headers)
    assert r.status_code == 200 and r.json()["status"] == "failed"
    r = client.post("/sms/cancel-waiting", headers=staff_headers)
    assert r.json()["cancelled"] == 1  # only the other one in this barangay
    assert client.post(f"/sms/{other}/cancel", headers=staff_headers).status_code == 403


def test_start_evacuation_texts_every_registered_number(
    client, staff_headers, barangay, center, evacuee, monkeypatch
):
    """Pre-registered mobile numbers get one alert naming the open center and its address."""
    monkeypatch.setattr(sms, "ENABLED", True)
    for name, phone in (
        ("Maria Dela Cruz", "0917 123 4567"),
        ("Pedro Santos", None),
        ("Ana Reyes", "09181112222"),
    ):
        r = client.post(
            "/evacuees",
            json={
                "full_name": name,
                "contact_number": phone,
                "registered_barangay_id": barangay["id"],
            },
        )
        assert r.status_code in (200, 201), r.text
    r = client.post(
        "/incidents",
        json={
            "disaster_type": "Flood",
            "evacuation_center_id": center["id"],
            "barangay_id": barangay["id"],
        },
        headers=staff_headers,
    )
    assert r.status_code in (200, 201), r.text
    alerts = [
        m
        for m in client.get("/sms/log", headers=staff_headers).json()
        if m["kind"] == "evacuation_start"
    ]
    assert len(alerts) == 2  # Juan and Maria share a number; Pedro has none
    assert all(
        "BUKAS" in m["body"] and "Test Elementary School (123 Test St)" in m["body"] for m in alerts
    )


def test_barangay_status_lists_residents_who_cannot_get_texts(client, staff_headers, barangay):
    for name, phone in (
        ("Asiana Solis", "09395473256"),
        ("Ian Feruelo", "0912345678"),  # 10 digits: not valid
        ("Nicolai Lecaroz", None),
    ):
        r = client.post(
            "/evacuees",
            json={
                "full_name": name,
                "contact_number": phone,
                "registered_barangay_id": barangay["id"],
            },
        )
        assert r.status_code in (200, 201), r.text
    st = client.get("/sms/barangay-status", headers=staff_headers).json()
    assert st["residents_total"] == 3 and st["can_text"] == 1
    reasons = {m["full_name"]: m["reason"] for m in st["missing"]}
    assert reasons == {"Ian Feruelo": "invalid", "Nicolai Lecaroz": "none"}


def test_counts_cover_last_evacuation_not_old_tests(client, staff_headers, db_session, barangay):
    import datetime as dt

    import models

    old = sms.SmsMessage(
        phone="+639170000001",
        body="old",
        kind="test",
        barangay_id=barangay["id"],
        status="failed",
        created_at=dt.datetime.utcnow() - dt.timedelta(days=3),
    )
    db_session.add(old)
    inc = models.Incident(
        barangay_id=barangay["id"], disaster_type="Flood", started_at=dt.datetime.utcnow()
    )
    db_session.add(inc)
    db_session.commit()
    st = client.get("/sms/barangay-status", headers=staff_headers).json()
    assert st["counts"]["failed"] == 0
    assert st["scope"] in ("active", "last")


def test_custom_evacuation_message_is_sent(
    client, staff_headers, barangay, center, evacuee, monkeypatch
):
    monkeypatch.setattr(sms, "ENABLED", True)
    text = "Barangay Test: BUKAS na po ang Test Elementary School. Lumikas na po ngayon."
    r = client.post(
        "/incidents",
        json={
            "disaster_type": "Flood",
            "evacuation_center_id": center["id"],
            "barangay_id": barangay["id"],
            "sms_message": text,
        },
        headers=staff_headers,
    )
    assert r.status_code in (200, 201), r.text
    alerts = [
        m
        for m in client.get("/sms/log", headers=staff_headers).json()
        if m["kind"] == "evacuation_start"
    ]
    assert [m["body"] for m in alerts] == [text]


def test_announcement_goes_to_every_registered_number(client, staff_headers, barangay, evacuee):
    r = client.post(
        "/evacuees",
        json={
            "full_name": "Ana Reyes",
            "contact_number": "09181112222",
            "registered_barangay_id": barangay["id"],
        },
    )
    assert r.status_code in (200, 201)
    r = client.post(
        "/sms/announce",
        json={"message": "  Relief goods  bukas ng 8 AM sa covered court. "},
        headers=staff_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["queued"] == 2
    log = [
        m
        for m in client.get("/sms/log", headers=staff_headers).json()
        if m["kind"] == "announcement"
    ]
    assert len(log) == 2 and log[0]["body"] == "Relief goods bukas ng 8 AM sa covered court."
    again = client.post("/sms/announce", json={"message": "Another one"}, headers=staff_headers)
    assert again.status_code == 429
    assert (
        client.post("/sms/announce", json={"message": " "}, headers=staff_headers).status_code
        == 422
    )


def test_resend_all_failed_skips_cancelled_and_old(client, staff_headers, db_session, barangay):
    import datetime as dt

    a = _add(db_session, barangay["id"], "failed")
    c = sms.SmsMessage(
        phone="+639170000002",
        body="x",
        kind="test",
        barangay_id=barangay["id"],
        status="failed",
        error="Cancelled by brgytest",
    )
    old = sms.SmsMessage(
        phone="+639170000003",
        body="x",
        kind="test",
        barangay_id=barangay["id"],
        status="failed",
        created_at=dt.datetime.utcnow() - dt.timedelta(days=2),
    )
    db_session.add_all([c, old])
    db_session.commit()
    r = client.post("/sms/retry-failed", headers=staff_headers)
    assert r.status_code == 200 and r.json()["queued"] == 1
    db_session.expire_all()
    assert db_session.get(sms.SmsMessage, a).status == "queued"


def test_device_takes_each_message_once(client, db_session, barangay, monkeypatch):
    monkeypatch.setenv("SMS_DEVICE_KEY", "k")
    _add(db_session, barangay["id"], "queued", "+639170000001")
    _add(db_session, barangay["id"], "queued", "+639170000002")
    first = client.get("/sms/device/next", headers={"X-SMS-Key": "k"}).json()
    second = client.get("/sms/device/next", headers={"X-SMS-Key": "k"}).json()
    assert first["id"] != second["id"]
    assert client.get("/sms/device/next", headers={"X-SMS-Key": "k"}).status_code == 204

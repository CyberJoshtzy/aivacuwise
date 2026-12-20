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

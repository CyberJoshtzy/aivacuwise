"""Every change tells open pages on other laptops to refresh."""

import main


def test_any_change_sends_one_live_refresh(client, staff_headers, monkeypatch):
    sent = []

    async def fake_notify(barangay_id):
        sent.append(barangay_id)

    monkeypatch.setattr(main, "_bl_notify", fake_notify)
    # SMS announcements have no broadcast of their own; the middleware must cover them.
    r = client.post(
        "/sms/announce", json={"message": "Pagsubok lamang po ito."}, headers=staff_headers
    )
    assert r.status_code == 200, r.text
    assert sent == [None]


def test_device_polling_does_not_trigger_refresh(client, monkeypatch):
    sent = []

    async def fake_notify(barangay_id):
        sent.append(barangay_id)

    monkeypatch.setattr(main, "_bl_notify", fake_notify)
    client.post("/login", data={"username": "nobody", "password": "x"})
    assert sent == []

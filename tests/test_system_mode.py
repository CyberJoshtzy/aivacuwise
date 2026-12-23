"""The sidebar's online/offline badge: the system works in both modes."""

import socket

import system_mode


def _reset():
    system_mode._cache.update(at=0.0, online=False)


def test_offline_mode_when_no_internet(client, staff_headers, monkeypatch):
    def no_net(*a, **k):
        raise OSError("no route")

    monkeypatch.setattr(socket, "create_connection", no_net)
    _reset()
    r = client.get("/system/mode", headers=staff_headers)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["online"] is False and d["mode"] == "offline"
    assert "Entrance camera check-in" in d["works_offline"]


def test_online_mode_when_internet_answers(client, staff_headers, monkeypatch):
    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: Conn())
    _reset()
    d = client.get("/system/mode", headers=staff_headers).json()
    assert d["online"] is True and d["mode"] == "online"


def test_work_continues_offline(client, staff_headers, barangay, center, evacuee, monkeypatch):
    """With no internet, check-ins and evacuations still save on the laptop."""

    def no_net(*a, **k):
        raise OSError("no route")

    monkeypatch.setattr(socket, "create_connection", no_net)
    _reset()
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
    r = client.post(
        "/checkin",
        json={
            "evacuee_id": evacuee["id"],
            "evacuation_center_id": center["id"],
            "event_type": "check_in",
        },
        headers=staff_headers,
    )
    assert r.status_code in (200, 201), r.text
    inside = client.get(
        "/evacuation_centers/%d/evacuees" % center["id"], headers=staff_headers
    ).json()
    assert any(e["id"] == evacuee["id"] for e in inside)

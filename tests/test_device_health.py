"""The start-up check endpoint answers on the laptop and reports devices from their heartbeats."""

from datetime import UTC, datetime, timedelta

import camera_status
import device_health
import sms


def test_health_devices_reports_heartbeats(client):
    camera_status._last_seen.clear()
    camera_status._last_seen[(1, "entrance")] = {
        "at": datetime.now(UTC),
        "host": None,
        "stream_port": None,
    }
    camera_status._last_seen[(2, "entrance")] = {
        "at": datetime.now(UTC) - timedelta(minutes=5),
        "host": None,
        "stream_port": None,
    }
    sms._last_seen["at"] = datetime.utcnow()
    r = client.get("/health/devices", headers={"Authorization": ""})  # no sign-in needed
    assert r.status_code == 200
    body = r.json()
    assert body["server"] is True
    assert {"center_id": 1, "kind": "entrance", "online": True} in body["cameras"]
    assert {"center_id": 2, "kind": "entrance", "online": False} in body["cameras"]
    assert body["sms_device_online"] is True
    assert '"kind":"entrance","online":true' in r.text  # the start-up script reads this exact text
    camera_status._last_seen.clear()
    sms._last_seen["at"] = None


def test_health_devices_refuses_other_computers(client, monkeypatch):
    monkeypatch.setattr(device_health, "LOCAL_HOSTS", {"127.0.0.1"})
    assert client.get("/health/devices").status_code == 403


def test_health_devices_refuses_proxied_requests(client):
    r = client.get("/health/devices", headers={"Authorization": "", "X-Forwarded-For": "1.2.3.4"})
    assert r.status_code == 403

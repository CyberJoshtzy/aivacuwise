"""GET /dashboard/summary must count each evacuee once, at the center of their latest
check-in, and must agree with /evacuation_centers/{id}/evacuees."""


def _post(client, headers, evacuee_id, center_id, event):
    resp = client.post(
        "/checkin",
        json={"evacuee_id": evacuee_id, "evacuation_center_id": center_id, "event_type": event},
        headers=headers,
    )
    assert resp.status_code in (200, 201), resp.text


def _centers(summary):
    return {c["id"]: c for b in summary["barangays"] for c in b["centers"]}


def test_summary_counts_latest_checkin_only(client, staff_headers, evacuee, center, second_center):
    _post(client, staff_headers, evacuee["id"], center["id"], "check_in")
    _post(client, staff_headers, evacuee["id"], second_center["id"], "check_in")

    summary = client.get("/dashboard/summary", headers=staff_headers).json()
    centers = _centers(summary)
    assert centers[center["id"]]["occupancy"] == 0
    assert centers[second_center["id"]]["occupancy"] == 1
    person = centers[second_center["id"]]["evacuees"][0]
    assert person["id"] == evacuee["id"]
    assert person["full_name"] == evacuee["full_name"]
    assert person["since"]

    for cid, c in centers.items():
        listing = client.get(f"/evacuation_centers/{cid}/evacuees", headers=staff_headers).json()
        assert sorted(e["id"] for e in listing) == sorted(e["id"] for e in c["evacuees"])


def test_summary_after_checkout_is_empty(client, staff_headers, evacuee, center):
    _post(client, staff_headers, evacuee["id"], center["id"], "check_in")
    _post(client, staff_headers, evacuee["id"], center["id"], "check_out")

    centers = _centers(client.get("/dashboard/summary", headers=staff_headers).json())
    assert centers[center["id"]]["occupancy"] == 0
    assert centers[center["id"]]["evacuees"] == []

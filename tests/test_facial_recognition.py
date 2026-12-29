"""Covers the two endpoints the Raspberry Pi client depends on:
POST /evacuees/{id}/facial_embedding (used by enroll.py) and
GET /evacuees/enrolled_faces (used by recognize.py to load known faces).

These don't touch the camera or face_recognition library at all - they just
confirm the backend correctly stores and returns whatever embedding vector
it's given. Camera/matching accuracy is tested separately on the Pi itself,
not something a backend unit test can meaningfully check.
"""


def test_set_and_retrieve_facial_embedding(client, staff_headers, evacuee):
    fake_embedding = [0.1] * 128  # face_recognition embeddings are 128-d

    set_resp = client.post(
        f"/evacuees/{evacuee['id']}/facial_embedding",
        json={"embedding": fake_embedding},
        headers=staff_headers,
    )
    assert set_resp.status_code == 200, set_resp.text

    enrolled = client.get("/evacuees/enrolled_faces", headers=staff_headers)
    assert enrolled.status_code == 200
    matches = [f for f in enrolled.json() if f["evacuee_id"] == evacuee["id"]]
    assert len(matches) == 1
    assert matches[0]["embedding"] == fake_embedding
    assert matches[0]["full_name"] == "Juan Dela Cruz"


def test_facial_embedding_marks_identification_method(client, staff_headers, evacuee):
    client.post(
        f"/evacuees/{evacuee['id']}/facial_embedding",
        json={"embedding": [0.2] * 128},
        headers=staff_headers,
    )
    listing = client.get("/evacuees", headers=staff_headers)
    assert listing.status_code == 200
    match = [e for e in listing.json() if e["id"] == evacuee["id"]][0]
    assert match["identification_method"] == "facial_recognition"


def test_enrolled_faces_excludes_evacuees_without_embeddings(client, staff_headers, evacuee):
    # `evacuee` was never given a facial_embedding, so it must not appear here.
    enrolled = client.get("/evacuees/enrolled_faces", headers=staff_headers)
    ids = [f["evacuee_id"] for f in enrolled.json()]
    assert evacuee["id"] not in ids


def test_facial_embedding_rejects_unknown_evacuee(client, staff_headers):
    resp = client.post(
        "/evacuees/999999/facial_embedding",
        json={"embedding": [0.1] * 128},
        headers=staff_headers,
    )
    assert resp.status_code == 404


def test_per_angle_signatures_are_stored_and_returned(client, staff_headers, evacuee):
    avg, left, front, right = [0.1] * 128, [0.2] * 128, [0.3] * 128, [0.4] * 128
    resp = client.post(
        f"/evacuees/{evacuee['id']}/facial_embedding",
        json={"embedding": avg, "embeddings": [left, front, right]},
        headers=staff_headers,
    )
    assert resp.status_code in (200, 201), resp.text

    faces = client.get("/evacuees/enrolled_faces", headers=staff_headers).json()
    mine = [f for f in faces if f["evacuee_id"] == evacuee["id"]][0]
    assert mine["embedding"] == avg  # older entrance cameras keep using the average
    assert mine["embeddings"] == [avg, left, front, right]


def test_old_single_signature_still_listed_as_one(client, staff_headers, evacuee):
    client.post(
        f"/evacuees/{evacuee['id']}/facial_embedding",
        json={"embedding": [0.5] * 128},
        headers=staff_headers,
    )
    faces = client.get("/evacuees/enrolled_faces", headers=staff_headers).json()
    mine = [f for f in faces if f["evacuee_id"] == evacuee["id"]][0]
    assert mine["embeddings"] == [[0.5] * 128]


def test_enrolled_faces_marks_residents_from_another_barangay(
    client, staff_headers, evacuee, center
):
    """A camera at a center of another barangay still gets the resident, marked as a guest."""
    client.post(
        "/evacuees/%d/facial_embedding" % evacuee["id"],
        json={"embedding": [0.1] * 128},
        headers=staff_headers,
    )
    other = client.post("/barangays", json={"name": "Barangay 194"}).json()  # signed in as admin
    far = client.post(
        "/evacuation_centers",
        json={
            "name": "Barrio Obrero ES",
            "address": "Tondo",
            "capacity": 50,
            "barangay_id": other["id"],
        },
    ).json()
    home = client.get(
        "/evacuees/enrolled_faces?center_id=%d" % center["id"], headers=staff_headers
    ).json()
    away = client.get(
        "/evacuees/enrolled_faces?center_id=%d" % far["id"], headers=staff_headers
    ).json()
    mine = [f for f in home if f["evacuee_id"] == evacuee["id"]][0]
    there = [f for f in away if f["evacuee_id"] == evacuee["id"]][0]
    assert mine["guest"] is False
    assert there["guest"] is True and there["home_barangay"]

"""Pre-registration fills in the address when the last name matches a registered family."""


def test_families_list_includes_member_address(client, staff_headers, barangay):
    r = client.post(
        "/households",
        json={
            "registered_barangay_id": barangay["id"],
            "members": [
                {
                    "full_name": "Roberto Cruz Santos",
                    "birthdate": "1980-05-01",
                    "sex": "Male",
                    "address": "123 Rizal St.",
                    "contact_number": None,
                    "is_head_of_family": True,
                }
            ],
        },
        headers=staff_headers,
    )
    assert r.status_code in (200, 201), r.text
    fams = client.get("/barangays/%d/families" % barangay["id"], headers=staff_headers).json()
    member = fams[0]["members"][0]
    assert member["address"] == "123 Rizal St."
    assert "home_barangay" in member


def test_preregister_page_has_no_removed_hints(client):
    html = client.get("/static/app/preregister.html").text
    assert "No mobile? Leave blank" not in html
    assert "Give trackers first" not in html
    assert 'id="sameName"' in html

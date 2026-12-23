"""End-to-end check of every portal: pages load, sign-up, approval and sign-in for the
barangay official, City Hall administrator and resident."""

import pathlib

import pytest

PAGES = sorted(
    p.name for p in (pathlib.Path(__file__).parent.parent / "static" / "app").glob("*.html")
)


@pytest.fixture(autouse=True)
def no_codes(monkeypatch):
    monkeypatch.delenv("REGISTRATION_CODE", raising=False)
    monkeypatch.delenv("ADMIN_REGISTRATION_CODE", raising=False)


@pytest.mark.parametrize("page", PAGES)
def test_every_page_loads(client, page):
    r = client.get("/static/app/" + page)
    assert r.status_code == 200, page
    assert "app.js?v=" in r.text or page in ("index.html",), page


def test_shared_assets_load(client):
    for path in (
        "/static/app/app.js",
        "/static/app/app.css",
        "/static/logo.webp",
        "/static/fonts/fonts.css",
    ):
        assert client.get(path).status_code == 200, path


def test_city_hall_sign_up_approve_sign_in(client, approve):
    body = {
        "first_name": "Liza",
        "last_name": "Santos",
        "email": "liza.santos@manila.gov.ph",
        "position": "mayor",
        "office": "mayor",
        "employee_id": "CH-0001",
        "mobile_number": "09171234567",
        "password": "CityHall2026",
    }
    r = client.post("/admin/register", json=body)
    assert r.status_code == 201, r.text
    login = {"username": body["email"], "password": body["password"]}
    assert client.post("/login", data=login).status_code == 403  # waiting for approval
    approve(body["email"])
    r = client.post("/login", data=login)
    assert r.status_code == 200, r.text
    me = client.get("/users/me", headers={"Authorization": "Bearer " + r.json()["access_token"]})
    assert me.json()["role"] == "city_admin"


def test_resident_sign_in_with_registered_number(client, barangay):
    r = client.post(
        "/evacuees",
        json={
            "full_name": "Maria Clara Reyes",
            "contact_number": "09181234567",
            "registered_barangay_id": barangay["id"],
        },
    )
    assert r.status_code in (200, 201), r.text
    r = client.post(
        "/resident/login",
        json={"first_name": "Maria", "last_name": "Reyes", "mobile_number": "0918 123 4567"},
    )
    assert r.status_code == 200, r.text
    wrong = client.post(
        "/resident/login",
        json={"first_name": "Maria", "last_name": "Reyes", "mobile_number": "09180000000"},
    )
    assert wrong.status_code in (401, 404)


def test_old_prototype_links_redirect_to_the_website(client):
    assert (
        client.get("/dashboard", follow_redirects=False).headers["location"]
        == "/static/app/dashboard.html"
    )
    assert (
        client.get("/kiosk", follow_redirects=False).headers["location"] == "/static/app/live.html"
    )

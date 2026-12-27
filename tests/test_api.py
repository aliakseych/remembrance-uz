import json

import pytest


@pytest.mark.parametrize("host, expected", [
    ("xotira-abadiy.uz", "/uz"), ("www.xotira-abadiy.uz", "/uz"), ("remembrance.uz", "/ru"),
    ("WWW.Remembrance.uz:443", "/ru"), ("testserver", "/en"),
])
def test_first_visit_language_follows_the_domain(client, host, expected):
    headers = {"Host": host, "Accept-Language": "en"}
    assert client.get("/", headers=headers).headers["location"] == expected
    assert client.get("/", headers=headers | {"Cookie": "lang=uz-cyrl"}).headers["location"] == "/uz-cyrl"
    assert 'lang="en"' in client.get("/en", headers=headers).text


def test_api_exposes_only_published_public_fields(admin, client, db):
    client.post("/ru/suggest", data={
        "name": "Синовов", "category": "1", "status": "fallen", "sources": "Архив", "submitter": "SECRET-SUBMITTER",
        "contact": "SECRET-CONTACT", "relation": "SECRET-RELATION", "consent": "1"})
    admin.post("/suggestions/1", {"action": "approve"})  # its legal_note names the relation
    public = admin.person(name__uz_latn="Ochiqov", legal_basis="heirs_consent", legal_note="SECRET-LEGAL")
    admin.publish(public)
    draft = admin.person(name__uz_latn="Yashirinov")
    admin.post(f"/people/{public}/documents", {"title.ru": "SECRET-DOCUMENT", "rights_note": "x"},
               files={"file": ("a.png", b"\x89PNG\r\n\x1a\n0000")})
    db.execute("INSERT INTO messages (person_id, author, text, lang, consent_text, status)"
               " VALUES (?, 'SECRET-AUTHOR', 'SECRET-MESSAGE', 'ru', 'x', 'hidden')", (public,))
    db.commit()

    listing = client.get("/api/v1/people").json()
    assert [p["id"] for p in listing["items"]] == [public] and listing["total"] == 1
    assert client.get(f"/api/v1/people/{draft}").status_code == 404
    assert client.get("/api/v1/people/1").status_code == 404  # the approved suggestion is a draft
    everything = json.dumps([listing, client.get(f"/api/v1/people/{public}").json(),
                             client.get("/api/v1/statistics").json()], ensure_ascii=False)
    for secret in ("SECRET", "Yashirinov", "legal", "verification"):
        assert secret not in everything, secret
    assert client.get("/api/v1/statistics").json()["total"] == 1


def test_api_filters_and_bounds_pages(admin, client):
    for name in ("Ahmedov", "Botirov", "Valiyev"):
        admin.publish(admin.person(name__uz_latn=name, region_id="1"))
    page = client.get("/api/v1/people", params={"per_page": 2, "page": 2}).json()
    assert (page["total"], page["pages"], [p["name"]["uz_latn"] for p in page["items"]]) == (3, 2, ["Valiyev"])
    assert client.get("/api/v1/people", params={"q": "Ботиров"}).json()["total"] == 1
    for unknown in ("category", "region", "medal"):
        assert client.get("/api/v1/people", params={unknown: "nothing"}).json()["total"] == 0, unknown
    for bad in ({"per_page": 101}, {"per_page": 0}, {"page": 0}, {"page": 10**30}, {"status": "x"}):
        r = client.get("/api/v1/people", params=bad)
        assert r.status_code == 422 and r.headers["content-type"] == "application/json", bad


def test_api_is_rate_limited_and_open_to_other_sites(client):
    preflight = client.options("/api/v1/people", headers={"Origin": "https://example.org"})
    assert preflight.status_code == 204 and preflight.headers["access-control-allow-origin"] == "*"
    r = client.get("/api/v1/regions", headers={"Origin": "https://example.org"})
    assert r.headers["access-control-allow-origin"] == "*" and "access-control-allow-credentials" not in r.headers
    assert "access-control-allow-origin" not in client.get("/ru").headers
    codes = [client.get("/api/v1/regions").status_code for _ in range(120)]
    assert codes == [200] * 119 + [429]


@pytest.mark.parametrize("host, title", [("docs.xotira-abadiy.uz", "Xotira abadiy"), ("docs.remembrance.uz", "Remembrance")])
def test_docs_host_serves_documentation_and_no_admin(client, host, title):
    headers = {"Host": host}
    page = client.get("/", headers=headers)
    assert page.status_code == 200 and title in page.text and "swagger-ui-bundle.js" in page.text
    for path in ("/admin", "/admin/login", "/ru"):
        assert client.get(path, headers=headers).status_code == 404, path
    assert client.post("/admin/login", headers=headers, data={"username": "editor"}).status_code == 404
    schema = client.get("/api/openapi.json", headers=headers).json()
    assert schema["info"]["title"].startswith(title)
    assert schema["paths"] and all(path.startswith("/api/v1/") for path in schema["paths"])

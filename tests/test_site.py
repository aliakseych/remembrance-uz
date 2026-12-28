import io
import re

import pytest
from fastapi.testclient import TestClient

from app import security
from app.config import Settings
from app.main import create_app

SUGGESTION = {"name": "Синовов Ўктам", "category": "1", "status": "fallen", "region": "2", "birth": "1920",
              "death": "05.1943", "story": "Рассказ", "sources": "Семейный архив", "submitter": "Внук Синовов",
              "contact": "+998000000000", "relation": "внук", "consent": "1"}
MESSAGE = {"author": "Автор", "text": "Помним <b>всегда</b>", "consent": "1"}


def test_whole_path_from_suggestion_to_message(client, admin):
    assert client.post("/ru/suggest", data=SUGGESTION).status_code == 303
    assert "+998000000000" in admin.get("/suggestions").text
    location = admin.post("/suggestions/1", {"action": "approve"}).headers["location"]
    person = int(re.search(r"/people/(\d+)", location)[1])

    page = f"/ru/person/{person}"
    assert client.get(page).status_code == 404  # still a draft
    assert admin.publish(person).status_code == 303
    text = client.get(page).text
    assert "Синовов" in text and "май 1943" in text
    assert "+998000000000" not in text and "Внук Синовов" not in text

    for spelling in ("sinovov", "O'ktam", "Ўктам", "Öktam", "уктам"):
        assert page in client.get("/ru/people", params={"q": spelling}).text, spelling

    assert "done=flower#" in client.post(page + "/flower").headers["location"]
    assert "done=flower_already#" in client.post(page + "/flower").headers["location"]
    assert "Цветов: 1" in client.get(page).text

    assert client.post(page + "/message", data=MESSAGE).status_code == 303
    assert "Помним" not in client.get(page).text
    assert admin.post("/messages/1", {"action": "published"}).status_code == 400
    admin.post("/messages/1", {"action": "published", "confirmed": "1"})
    assert "Помним &lt;b&gt;всегда" in client.get(page).text
    assert "Помним" in client.get("/en/stories").text
    admin.post("/messages/1", {"action": "hidden"})
    assert "Помним" not in client.get(page).text

    admin.post(f"/people/{person}/state", {"state": "draft"})
    assert client.get(page).status_code == 404


@pytest.mark.parametrize("missing", ["consent", "contact", "relation", "sources", "name"])
def test_suggestion_needs_every_required_field(client, db, missing):
    r = client.post("/uz/suggest", data={k: v for k, v in SUGGESTION.items() if k != missing})
    assert r.status_code == 422 and SUGGESTION["story"] in r.text
    assert db.execute("SELECT count(*) FROM suggestions").fetchone()[0] == 0


def test_honeypot_accepts_and_drops(client, db):
    assert client.post("/ru/suggest", data=SUGGESTION | {"website": "spam"}).status_code == 303
    assert db.execute("SELECT count(*) FROM suggestions").fetchone()[0] == 0


def test_public_forms_are_rate_limited(client):
    codes = [client.post("/ru/suggest", data=SUGGESTION).status_code for _ in range(6)]
    assert codes == [303] * 5 + [422]


def test_flower_next_day_and_no_address_kept(client, admin, db, monkeypatch):
    from datetime import date
    person = admin.person()
    admin.publish(person)
    path = f"/ru/person/{person}/flower"
    client.post(path)
    assert "testclient" not in str([tuple(r) for r in db.execute("SELECT * FROM flower_visits")])
    monkeypatch.setattr(security, "today", lambda: date(2999, 1, 1))
    assert "done=flower#" in client.post(path).headers["location"]
    assert db.execute("SELECT flowers FROM people").fetchone()[0] == 2
    assert db.execute("SELECT count(*) FROM flower_visits").fetchone()[0] == 1


@pytest.mark.parametrize("fields", [
    {"cause__ru": "Причина"}, {"status": "veteran"}, {"category_id": "7"},
])
def test_sensitive_records_need_a_legal_basis(admin, client, fields):
    person = admin.person(**fields)
    assert admin.publish(person).status_code == 422
    assert client.get(f"/ru/person/{person}").status_code == 404
    person = admin.person(**fields, legal_basis="heirs_consent", legal_note="Согласие от 01.02.2026")
    assert admin.publish(person).status_code == 303
    assert "Согласие от" not in client.get(f"/ru/person/{person}").text


def test_no_publishing_without_a_source(admin):
    assert admin.publish(admin.person(sources="")).status_code == 422


def test_published_record_cannot_lose_its_legal_basis(admin, client):
    person = admin.person()
    admin.publish(person)
    r = admin.post(f"/people/{person}", {"name.uz_latn": "Sinovov", "status": "fallen", "category_id": "1",
                                         "sources": "Архив", "cause.ru": "Секретная причина",
                                         "confirmed": "1"})
    assert r.status_code == 422 and "Нужны правовое основание" in r.text
    assert "Секретная причина" not in client.get(f"/ru/person/{person}").text


def test_public_history_names_fields_but_not_old_values(admin, client):
    person = admin.person(name__uz_latn="Xatoyev")
    admin.publish(person)
    admin.post(f"/people/{person}", {"name.uz_latn": "Sinovov", "status": "fallen", "category_id": "1",
                                     "sources": "Архив", "note": "Исправлено по архиву",
                                     "confirmed": "1"})
    text = client.get(f"/ru/person/{person}").text
    assert "Изменено: имя" in text and "Исправлено по архиву" in text
    assert "Xatoyev" not in text and "Хатоев" not in text


@pytest.mark.parametrize("path", ["", "/people", "/people/1", "/suggestions", "/messages", "/texts", "/import",
                                  "/import/template.csv", "/lists/quotes", "/documents/1"])
def test_admin_pages_need_a_session(client, path):
    r = client.get("/admin" + path)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_admin_posts_need_the_csrf_token(admin, db):
    r = admin.http.post("/admin/lists/medals/new", data={"name.ru": "X", "slug": "x"})
    assert r.status_code == 403
    assert not db.execute("SELECT 1 FROM medals WHERE slug = 'x'").fetchone()


def test_cross_site_posts_are_refused(client):
    for headers in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
        assert client.post("/ru/suggest", data=SUGGESTION, headers=headers).status_code == 403


def test_login_is_closed_without_credentials(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, secret_key="k"))
    c = TestClient(app, base_url="https://testserver", follow_redirects=False)
    assert c.post("/admin/login", data={"username": "", "password": ""}).status_code == 503
    assert c.get("/admin").status_code == 303


def test_login_attempts_are_limited(client):
    wrong = {"username": "editor", "password": "wrong"}
    assert [client.post("/admin/login", data=wrong).status_code for _ in range(11)] == [401] * 10 + [429]
    assert client.post("/admin/login", data={"username": "editor", "password": "correct horse"}).status_code == 429


def test_login_cookie_is_protected(client):
    r = client.post("/admin/login", data={"username": "editor", "password": "correct horse"})
    cookie = r.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=strict" in cookie


def test_oversized_public_body_is_refused(client):
    assert client.post("/ru/suggest", data=SUGGESTION | {"story": "x" * 70_000}).status_code == 413
    stream = (b"story=" + b"x" * 40_000 for _ in range(3))  # no Content-Length
    r = client.post("/ru/suggest", content=stream, headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def test_documents_need_type_rights_and_publication(admin, client, settings):
    seeded = set(settings.documents_dir.iterdir())
    person = admin.person()
    admin.publish(person)
    path = f"/people/{person}/documents"
    fields = {"title.ru": "Справка", "rights_note": "Семейный архив"}
    assert admin.post(path, fields, files={"file": ("a.png", b"<svg onload=alert(1)>")}).status_code == 422
    assert admin.post(path, fields | {"rights_note": ""}, files={"file": ("a.png", PNG)}).status_code == 422
    assert admin.post(path, fields, files={"file": ("../../a.html", PNG)}).status_code == 303
    assert client.get("/ru/document/1").status_code == 404
    assert admin.post("/documents/1", {"action": "publish"}).status_code == 422
    assert client.get("/ru/document/1").status_code == 404
    admin.post("/documents/1", {"action": "publish", "confirmed": "1"})
    r = client.get("/ru/document/1")
    assert r.content == PNG and r.headers["content-type"] == "image/png"
    admin.post(f"/people/{person}/delete")
    assert set(settings.documents_dir.iterdir()) == seeded


CSV = """name_ru;name_uz_latn;birth;death;category;region;status;sources
Иванов;;1920;09.05.1943;ww2;tashkent;fallen;Книга | https://example.org/
;Sinovov;1943;1920;ww2;;;
;;;;ww2;;;
Петров;;13.13.1943;;нет;;;
Иванов;;1920;1943-05-09;ww2;;;
"""


def test_csv_dry_run_then_import(admin, db):
    r = admin.post("/import", files={"file": ("p.csv", io.BytesIO(CSV.encode("utf-8-sig")))})
    assert "Готовы к импорту: 1. С ошибками: 4." in r.text
    for error in ("дата смерти раньше", "нет имени", "неверная дата", "повтор строки 2"):
        assert error in r.text
    assert db.execute("SELECT count(*) FROM people").fetchone()[0] == 0
    batch = re.search(r'action="/admin(/import/[^"]+)"', r.text)[1]
    assert admin.post(batch).status_code == 303
    assert [tuple(r) for r in db.execute("SELECT death, verification FROM people")] == [("1943-05-09", "draft")]
    assert admin.post(batch).status_code == 404  # a second click adds nothing


def test_csv_template_can_be_imported_back(admin):
    header = admin.get("/import/template.csv").content
    row = b"\xd0\x98\xd0\xb2\xd0\xb0\xd0\xbd" + b"," * header.count(b",")
    r = admin.post("/import", files={"file": ("p.csv", header + row)})
    assert "нет значения «» в справочнике" in r.text  # only the category is missing


def test_lists_are_editable_and_protected_from_dangling(admin, client):
    values = {"name.ru": "Новая категория", "slug": "new-one", "active": "1"}
    assert admin.post("/lists/categories/new", values).status_code == 303
    assert "Новая категория" in client.get("/ru").text
    assert admin.post("/lists/categories/new", values).status_code == 422
    admin.person()
    assert admin.post("/lists/categories/1/delete").status_code == 422


def test_edited_text_reaches_new_latin(admin, client):
    admin.post("/texts/home.subtitle", {"value.uz_latn": "Shon-sharaf choʻqqisi"})
    assert "Şon-şaraf çöqqisi" in client.get("/uz-new").text
    assert admin.post("/texts/people.found", {"value.ru": "без подстановки"}).status_code == 422


def test_people_are_listed_by_name(admin, client):
    for name in ("Yoqubov Anvar", "Ahmedov Zokir", "Sinovov Botir"):
        admin.publish(admin.person(name__uz_latn=name))
    text = client.get("/uz/people").text
    assert text.index("Ahmedov") < text.index("Sinovov") < text.index("Yoqubov")


def test_quotes_keep_the_published_language(client, db):
    db.execute("DELETE FROM quotes")
    db.execute("INSERT INTO quotes (text, lang, author, date, source_url)"
               " VALUES ('Shon-sharaf', 'uz_latn', 'A', '2026-05-08', 'https://example.org/')")
    db.commit()
    assert "Shon-sharaf" in client.get("/uz-new").text  # verbatim, not converted
    assert "Shon-sharaf" not in client.get("/ru").text


def test_calendar_and_statistics(admin, client):
    person = admin.person(death="09.05.1943", region_id="1")
    link = f"/person/{person}"
    admin.publish(person)
    assert link in client.get("/uz/calendar?month=5&day=9").text
    assert link not in client.get("/uz/calendar?month=5&day=10").text
    assert "year=1943" in client.get("/uz/stats").text
    assert client.get("/uz/calendar?month=2&day=30").status_code == 404


@pytest.mark.parametrize("lang", ["ru", "en", "uz", "uz-new", "uz-cyrl"])
def test_every_page_renders_in_every_language(admin, client, lang):
    admin.publish(admin.person(bio__ru="Текст", region_id="1"))
    for path in ("", "/people", "/people?view=table&sort=first", "/photos", "/person/1", "/person/1/correct", "/suggest", "/calendar", "/map", "/stories", "/stats", "/thanks",
                 "/about", "/privacy"):
        r = client.get(f"/{lang}{path}")
        assert r.status_code == 200, path
        assert "default-src 'none'" in r.headers["content-security-policy"]
    assert client.get(f"/{lang}/person/abc").status_code == 404


def test_root_redirects_by_language(client):
    assert client.get("/", headers={"Accept-Language": "ru-RU,ru;q=0.9"}).headers["location"] == "/ru"
    assert client.get("/", headers={"Accept-Language": "de"}).headers["location"] == "/uz"


def test_thanks_and_flowers_for_everyone(client, admin, db):
    assert client.post("/ru/thanks", data=MESSAGE | {"consent": ""}).status_code == 422
    assert client.post("/ru/thanks", data=MESSAGE).status_code == 303
    assert "Помним" not in client.get("/ru/thanks").text
    assert "Благодарность всем" in admin.get("/messages").text
    admin.post("/messages/1", {"action": "published", "confirmed": "1"})
    for path in ("/ru/thanks", "/ru"):
        assert "Помним &lt;b&gt;всегда" in client.get(path).text
    assert "Помним" not in client.get("/ru/stories").text

    assert client.post("/ru/flower").headers["location"] == "/ru?done=flower#flowers"
    assert "done=flower_already#" in client.post("/ru/flower").headers["location"]
    assert "Цветов: 1" in client.get("/ru").text


def test_portrait_is_shown_with_credit_and_can_be_replaced(admin, client, settings):
    text = client.get("/ru").text
    assert "/ru/portrait/1" in text and "creativecommons.org/licenses/by-sa/4.0" in text
    values = {"name.ru": "Имя", "credit": "Автор снимка", "license": "Разрешение", "source_url": "https://example.org/",
              "active": "1"}
    assert admin.post("/lists/portraits/1", values, files={"filename": ("a.png", b"<svg/>")}).status_code == 422
    assert admin.post("/lists/portraits/new", values).status_code == 422  # a new one needs a file
    assert admin.post("/lists/portraits/1", values, files={"filename": ("a.png", PNG)}).status_code == 303
    assert client.get("/ru/portrait/1").content == PNG
    assert [f.suffix for f in settings.documents_dir.iterdir()] == [".png"]
    assert "Автор снимка" in client.get("/ru").text
    admin.post("/lists/portraits/1", {k: v for k, v in values.items() if k != "active"})  # hidden, file kept
    assert client.get("/ru/portrait/1").status_code == 404
    assert "/portrait/" not in client.get("/ru").text
    assert admin.post("/lists/portraits/1/delete").status_code == 422  # quotes refer to it


def test_places_open_in_yandex_maps(admin, client):
    admin.post("/lists/memorials/new", {"name.ru": "Место", "lat": "41.31", "lon": "69.28", "active": "1"})
    assert "https://yandex.uz/maps/?pt=69.28,41.31&amp;z=16&amp;l=map" in client.get("/ru/map").text


def test_wall_shows_published_names_only(admin, client):
    admin.publish(admin.person(name__uz_latn="Sinovov Botir"))
    admin.person(name__uz_latn="Yashirinov Anvar")
    text = client.get("/uz").text
    assert "Sinovov Botir" in text and "Yashirinov" not in text


def test_a_laid_flower_stays_in_its_place():
    from app.public import MOST_FLOWERS_DRAWN, laid_stems
    assert laid_stems(0) == []
    assert set(laid_stems(12)) < set(laid_stems(30))
    assert len(laid_stems(10**6)) == MOST_FLOWERS_DRAWN


def bulk_ids(page):
    return re.search(r'name="id" value="([\d,]*)"', page.text)[1]


def test_bulk_legal_basis_then_publishing_for_everyone_found(admin, client, db):
    medic = {"category_id": "5"}  # a sensitive category
    first, second = admin.person(**medic), admin.person(name__uz_latn="Tajribayev Anvar", **medic)
    kept = admin.person(name__uz_latn="Misolov", legal_basis="heirs_consent", legal_note="Письмо", **medic)
    other = admin.person(name__uz_latn="Boshqa toifa")
    review = admin.post("/people/bulk/review", {"action": "legal", "scope": "all", "category": "5"})
    ids = bulk_ids(review)
    assert set(ids.split(",")) == {str(first), str(second), str(kept)}
    assert admin.post("/people/bulk", {"action": "legal", "id": ids, "legal_basis": "official_publication"}).status_code == 422
    assert db.execute("SELECT count(*) FROM people WHERE legal_basis = 'official_publication'").fetchone()[0] == 0
    r = admin.post("/people/bulk", {"action": "legal", "id": ids, "legal_basis": "official_publication", "legal_note": "Книга"})
    assert r.status_code == 422 and "Misolov" not in r.text and "Мисолов" in r.text  # its own basis stays
    assert [tuple(r) for r in db.execute("SELECT id, legal_basis, legal_note FROM people ORDER BY id")] == [
        (first, "official_publication", "Книга"), (second, "official_publication", "Книга"),
        (kept, "heirs_consent", "Письмо"), (other, "", "")]
    assert admin.post("/people/bulk", {"action": "published", "id": ids}).status_code == 400
    r = admin.post("/people/bulk", {"action": "published", "id": ids, "confirmed": "1", "back": "category=5"})
    assert r.headers["location"] == "/admin/people?category=5&done=bulk"
    assert client.get(f"/ru/person/{second}").status_code == 200
    assert client.get(f"/ru/person/{other}").status_code == 404


def test_bulk_publishing_leaves_unfounded_records_as_drafts(admin, client):
    good, bad = admin.person(), admin.person(name__uz_latn="Manbasiz", sources="")
    r = admin.post("/people/bulk", {"action": "published", "id": f"{good},{bad}", "confirmed": "1"})
    assert r.status_code == 422 and "Нужен хотя бы один источник" in r.text
    assert client.get(f"/ru/person/{good}").status_code == 200
    assert client.get(f"/ru/person/{bad}").status_code == 404


def test_bulk_delete_needs_the_number_of_records(admin, db):
    ids = f"{admin.person()},{admin.person(name__uz_latn='Ikkinchi')}"
    admin.person(name__uz_latn="Qoladi")
    assert admin.post("/people/bulk", {"action": "delete", "id": ids}).status_code == 422
    assert db.execute("SELECT count(*) FROM people").fetchone()[0] == 3
    assert admin.post("/people/bulk", {"action": "delete", "id": ids, "count": "2"}).status_code == 303
    assert db.execute("SELECT count(*) FROM people").fetchone()[0] == 1


def test_the_main_page_names_the_author(client):
    assert "https://t.me/megaplov" in client.get("/ru").text
    assert "linkedin.com/in/alexsayfi" in client.get("/en").text
    assert "megaplov" not in client.get("/ru/people").text


def test_search_word_longer_than_a_like_pattern(client):
    assert client.get("/ru/people?q=" + "я" * 90).status_code == 200

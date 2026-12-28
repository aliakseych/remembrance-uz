import json
import shutil
from datetime import date

import pytest
from fastapi.testclient import TestClient
from test_site import MESSAGE, SUGGESTION

from app import db as database
from app import security
from app.config import ROOT
from app.main import create_app


def test_failed_seed_is_retried(settings, tmp_path, monkeypatch):
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "quotes.json").write_text("broken")
    from dataclasses import replace
    broken = replace(settings, seed_dir=seed)
    with pytest.raises(json.JSONDecodeError):
        create_app(broken)
    shutil.copy(ROOT / "seed/quotes.json", seed)
    create_app(broken)
    db = database.connect(settings.db_path)
    assert [db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("categories", "regions")] == [8, 14]


def test_publishing_needs_confirmation(admin, client):
    person = admin.person()
    assert admin.post(f"/people/{person}/state", {"state": "published"}).status_code == 422
    assert admin.post("/people/bulk", {"action": "published", "id": person}).status_code == 400
    assert client.get(f"/ru/person/{person}").status_code == 404


def test_deleting_a_person_can_delete_the_suggestion(admin, client, db):
    client.post("/ru/suggest", data=SUGGESTION)
    admin.post("/suggestions/1", {"action": "approve"})
    note = db.execute("SELECT legal_note FROM people").fetchone()[0]
    assert "внук" in note and "согласие наследников не проверено" in note
    admin.post("/people/1/delete", {"suggestions": "1"})
    assert db.execute("SELECT count(*) FROM suggestions").fetchone()[0] == 0


def test_history_values_can_be_erased(admin, client, db):
    person = admin.person()
    admin.publish(person)
    admin.post(f"/people/{person}", {"name.uz_latn": "Yangi", "status": "fallen", "category_id": "1",
                                     "sources": "Архив", "note": "Лишнее", "confirmed": "1"})
    entry = db.execute("SELECT id FROM history WHERE action = 'updated'").fetchone()[0]
    assert "Лишнее" in client.get(f"/ru/person/{person}").text
    admin.post(f"/history/{entry}/erase")
    assert tuple(db.execute("SELECT fields, note FROM history WHERE id = ?", (entry,)).fetchone()) == ('{"name": null}', "")
    text = client.get(f"/ru/person/{person}").text
    assert "Изменено: имя" in text and "Лишнее" not in text
    assert "стёрто" in admin.get(f"/people/{person}").text


def test_message_keeps_the_consent_wording(admin, client, db):
    admin.publish(admin.person())
    client.post("/en/person/1/message", data=MESSAGE)
    assert "I agree" in db.execute("SELECT consent_text FROM messages").fetchone()[0]


def test_startup_deletes_expired_data(app, admin, client, db, monkeypatch):
    admin.publish(admin.person())
    client.post("/ru/person/1/flower")
    db.execute("INSERT INTO imports VALUES ('old', 'x', datetime('now', '-2 day')), ('new', 'x', CURRENT_TIMESTAMP)")
    db.commit()
    monkeypatch.setattr(security, "today", lambda: date(2999, 1, 1))
    with TestClient(app):
        pass
    assert [r[0] for r in db.execute("SELECT id FROM imports")] == ["new"]
    for table in ("flower_salt", "flower_visits"):
        assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert admin.get("").status_code == 200  # a live session survives


@pytest.mark.parametrize("path", ["/ru/person/", "/ru/document/", "/admin/people/", "/admin/lists/medals/"])
def test_huge_ids_are_not_found(admin, path):
    assert admin.http.get(path + "9" * 20).status_code == 404


def test_errors_keep_security_headers(app, client, settings):
    db = database.connect(settings.db_path)
    db.execute("DROP TABLE quotes")
    r = client.get("/ru")
    assert r.status_code == 500 and "content-security-policy" in r.headers


def test_login_body_is_small(client):
    assert client.post("/admin/login", data={"password": "x" * 70_000}).status_code == 413


def test_logout_revokes_a_copied_cookie(admin):
    cookie = admin.http.cookies["admin_session"]
    admin.post("/logout")
    admin.http.cookies.clear()
    assert admin.http.get("/admin/people", headers={"Cookie": f"admin_session={cookie}"}).status_code == 303


@pytest.mark.parametrize("a, b, same", [
    ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", True), ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
    ("::ffff:203.0.113.5", "203.0.113.5", True), ("203.0.113.5", "203.0.113.6", False)])
def test_visitor_key(a, b, same):
    assert (security.visitor_key(a) == security.visitor_key(b)) is same


VERSION_1 = """
CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sort_name TEXT NOT NULL);
CREATE TABLE categories (id INTEGER PRIMARY KEY, slug TEXT, name TEXT, icon TEXT NOT NULL);
CREATE TABLE messages (id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    author TEXT NOT NULL, relation TEXT NOT NULL, text TEXT NOT NULL, lang TEXT NOT NULL, consent_text TEXT NOT NULL,
    status TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX messages_status ON messages (status, person_id);
CREATE TABLE quotes (id INTEGER PRIMARY KEY, text TEXT, lang TEXT, author TEXT, date TEXT, occasion TEXT,
    source_url TEXT, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE texts (key TEXT, lang TEXT, value TEXT);
INSERT INTO people VALUES (1, '{"uz_latn": "Oʻktam Sinovov"}', 'oktam sinovov');
INSERT INTO categories VALUES (1, 'ww2', '{}', 'landmark');
INSERT INTO messages VALUES (5, 1, 'A', 'B', 'Text', 'ru', 'Consent', 'published', '2026-01-02 03:04:05');
INSERT INTO quotes VALUES (1, 'Q', 'ru', 'Шавкат Мирзиёев', '2026-05-08', '', 'https://example.org/', 1);
PRAGMA user_version = 1;
"""


def test_version_1_database_is_upgraded_without_losses(settings):
    if database.backend:
        pytest.skip("a database on Cloudflare starts at the current version")
    db = database.connect(settings.db_path)
    db.executescript(VERSION_1)
    database.init(settings)
    assert tuple(db.execute("SELECT * FROM messages").fetchone()) == (
        5, 1, "A", "B", "Text", "ru", "Consent", "published", "2026-01-02 03:04:05")
    assert db.execute("SELECT portrait_id FROM quotes WHERE id = 1").fetchone()[0] == 1
    assert "ru" in json.loads(db.execute("SELECT description FROM categories").fetchone()[0])
    assert (settings.documents_dir / "president.jpg").exists()
    assert tuple(db.execute("SELECT surname, given, patronymic, surname_ru FROM people").fetchone()) == (
        "sinovov", "oktam", "", "синовов")
    database.init(settings)  # a second start changes nothing
    assert db.execute("SELECT count(*) FROM portraits").fetchone()[0] == 1

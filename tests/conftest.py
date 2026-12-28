import re
import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from app import db as database
from app import dosql
from app.config import Settings
from app.main import create_app


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, secret_key="k" * 32, admin_username="editor", admin_password="correct horse")


@pytest.fixture
def app(settings, storage):
    return create_app(settings)


@pytest.fixture
def client(app):
    """A visitor."""
    return TestClient(app, base_url="https://testserver", follow_redirects=False)


@pytest.fixture
def db(app, settings):
    conn = database.connect(settings.db_path)
    yield conn
    conn.close()


class AdminClient:
    def __init__(self, app):
        self.http = TestClient(app, base_url="https://testserver", follow_redirects=False)
        assert self.http.post("/admin/login", data={"username": "editor", "password": "correct horse"}).status_code == 303
        self.csrf = re.search(r'name="csrf" value="([^"]+)"', self.http.get("/admin").text)[1]

    def get(self, path):
        return self.http.get("/admin" + path)

    def post(self, path, data=None, **kwargs):
        return self.http.post("/admin" + path, data={"csrf": self.csrf} | (data or {}), **kwargs)

    def person(self, **fields):
        """Create a draft person and return the id."""
        data = {"name.uz_latn": "Sinovov Oʻktam", "status": "fallen", "category_id": "1", "sources": "Архив"} | {
            k.replace("__", "."): v for k, v in fields.items()}
        r = self.post("/people/new", data)
        assert r.status_code == 303, r.text
        return int(re.search(r"/people/(\d+)", r.headers["location"])[1])

    def publish(self, person_id):
        return self.post(f"/people/{person_id}/state", {"state": "published", "confirmed": "1"})


@pytest.fixture
def admin(app):
    return AdminClient(app)


@pytest.fixture(autouse=True, params=["sqlite", "durable-object"])
def storage(request, settings, monkeypatch):
    """Every test also runs against the Cloudflare adapter, over an ordinary SQLite file."""
    if request.param == "sqlite":
        yield
        return
    raw = sqlite3.connect(settings.db_path, check_same_thread=False, isolation_level=None)
    raw.execute("PRAGMA foreign_keys = ON")
    lock = threading.RLock()

    def run(sql, params=()):
        with lock:
            if not params and sql.rstrip().rstrip(";").count(";"):
                raw.executescript(sql) if not raw.in_transaction else _statements(raw, sql)
                return [], []
            cursor = raw.execute(sql, params)
            return [c[0] for c in cursor.description or ()], [list(r) for r in cursor.fetchall()]

    def transaction(fn):
        with lock:
            raw.execute("SAVEPOINT atomic")
            try:
                result = fn()
            except BaseException:
                raw.execute("ROLLBACK TO atomic")
                raw.execute("RELEASE atomic")
                raise
            raw.execute("RELEASE atomic")
            return result

    monkeypatch.setattr(database, "backend", lambda: dosql.Connection(run, transaction))
    yield
    raw.close()


def _statements(raw, script):
    """executescript() would commit the open transaction, so run one statement at a time."""
    pending = ""
    for line in script.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            raw.execute(pending)
            pending = ""

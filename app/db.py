"""SQLite access: one short-lived connection per request."""
import json
import sqlite3
from pathlib import Path

from .config import ROOT, Settings
from .translit import sort_keys

SCHEMA_VERSION = 4


# Set where the database is not a file: returns a connection (app/dosql.py, on Cloudflare Workers).
backend = None


def atomic(db, fn):
    """Call fn in one transaction: all of its writes are kept, or none if it raises."""
    if hasattr(db, "atomic"):
        return db.atomic(fn)
    with db:
        return fn()


def connect(path: Path) -> sqlite3.Connection:
    if backend:
        return backend()
    # A request's dependency and handler may run in different worker threads,
    # one after the other, never at the same time.
    db = sqlite3.connect(path, timeout=10, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA secure_delete = ON")  # overwrite deleted personal data in the file
    return db


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def init(settings: Settings) -> None:
    """Create and seed the database on first start, upgrade an older one."""
    settings.documents_dir.mkdir(parents=True, exist_ok=True)
    settings.photos_dir.mkdir(exist_ok=True)
    db = connect(settings.db_path)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            schema = (ROOT / "app/schema.sql").read_text()
            # One transaction: a failed seed leaves an empty file, and the next start tries again.
            def create():
                db.executescript("BEGIN IMMEDIATE;" + schema)
                _seed(db, settings)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

            atomic(db, create)
            version = SCHEMA_VERSION
        elif version > SCHEMA_VERSION:
            raise RuntimeError(f"Database version {version}, expected {SCHEMA_VERSION}")
        for number in range(version + 1, SCHEMA_VERSION + 1):
            atomic(db, lambda number=number: _migrate(db, settings, number))
    finally:
        db.close()


def _migrate(db: sqlite3.Connection, settings: Settings, number: int) -> None:
    db.executescript("BEGIN IMMEDIATE;" + (ROOT / f"app/migrations/{number}.sql").read_text())
    if number == 2:
        _describe_categories(db)
        _seed_quotes(db, settings, "/9187")  # added to the seed together with version 2
        _seed_portraits(db, settings)
    if number == 4:
        for person_id, name in db.execute("SELECT id, name FROM people").fetchall():
            keys = sort_keys(json.loads(name))
            db.execute(f"UPDATE people SET {', '.join(f'{k} = :{k}' for k in keys)} WHERE id = :id",
                       keys | {"id": person_id})
    db.execute(f"PRAGMA user_version = {number}")


def _rows(name: str):
    return enumerate(json.loads((ROOT / "app/data" / name).read_text()))


def _describe_categories(db: sqlite3.Connection) -> None:
    for _, c in _rows("categories.json"):
        db.execute("UPDATE categories SET description = ? WHERE slug = ?", (dumps(c["description"]), c["slug"]))


def _seed_quotes(db: sqlite3.Connection, settings: Settings, source: str = "") -> None:
    path = settings.seed_dir / "quotes.json"
    if path.exists():
        db.executemany(
            "INSERT INTO quotes (text, lang, author, date, occasion, source_url)"
            " VALUES (:text, :lang, :author, :date, :occasion, :source_url)",
            [q for q in json.loads(path.read_text()) if q["source_url"].endswith(source)])


def _seed_portraits(db: sqlite3.Connection, settings: Settings) -> None:
    path = settings.seed_dir / "portraits.json"
    for p in json.loads(path.read_text()) if path.exists() else ():
        (settings.documents_dir / p["file"]).write_bytes((settings.seed_dir / p["file"]).read_bytes())
        portrait_id = db.execute(
            "INSERT INTO portraits (name, filename, credit, license, license_url, source_url) VALUES (?,?,?,?,?,?)",
            (dumps(p["name"]), p["file"], p["credit"], p["license"], p["license_url"], p["source_url"])).lastrowid
        db.executemany("UPDATE quotes SET portrait_id = ? WHERE author = ?", [(portrait_id, a) for a in p["quotes_by"]])


def _seed(db: sqlite3.Connection, settings: Settings) -> None:
    for i, c in _rows("categories.json"):
        db.execute("INSERT INTO categories (slug, name, description, sensitive, sort) VALUES (?,?,?,?,?)",
                   (c["slug"], dumps(c["name"]), dumps(c["description"]), c["sensitive"], i))
    for i, r in _rows("regions.json"):
        db.execute("INSERT INTO regions (slug, name, map_path, sort) VALUES (?,?,?,?)",
                   (r["slug"], dumps(r["name"]), r["map_path"], i))
    for i, m in _rows("medals.json"):
        db.execute("INSERT INTO medals (slug, name, sort) VALUES (?,?,?)", (m["slug"], dumps(m["name"]), i))
    _seed_quotes(db, settings)
    _seed_portraits(db, settings)

"""SQLite access: one short-lived connection per request."""
import json
import sqlite3
from pathlib import Path

from .config import ROOT, Settings

SCHEMA_VERSION = 1


def connect(path: Path) -> sqlite3.Connection:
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
    """Create and seed the database on first start."""
    settings.documents_dir.mkdir(parents=True, exist_ok=True)
    db = connect(settings.db_path)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            schema = (ROOT / "app/schema.sql").read_text()
            # One transaction: a failed seed leaves an empty file, and the next start tries again.
            with db:
                db.executescript("BEGIN IMMEDIATE;" + schema)
                _seed(db, settings.seed_dir)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            raise RuntimeError(f"Database version {version}, expected {SCHEMA_VERSION}")
    finally:
        db.close()


def _seed(db: sqlite3.Connection, seed_dir: Path) -> None:
    def rows(name):
        return enumerate(json.loads((ROOT / "app/data" / name).read_text()))

    for i, c in rows("categories.json"):
        db.execute("INSERT INTO categories (slug, name, icon, sensitive, sort) VALUES (?,?,?,?,?)",
                   (c["slug"], dumps(c["name"]), c["icon"], c["sensitive"], i))
    for i, r in rows("regions.json"):
        db.execute("INSERT INTO regions (slug, name, map_path, sort) VALUES (?,?,?,?)",
                   (r["slug"], dumps(r["name"]), r["map_path"], i))
    for i, m in rows("medals.json"):
        db.execute("INSERT INTO medals (slug, name, sort) VALUES (?,?,?)", (m["slug"], dumps(m["name"]), i))
    quotes = seed_dir / "quotes.json"
    if quotes.exists():
        db.executemany(
            "INSERT INTO quotes (text, lang, author, date, occasion, source_url)"
            " VALUES (:text, :lang, :author, :date, :occasion, :source_url)",
            json.loads(quotes.read_text()))

-- Version 2: portraits next to quotes, category descriptions, thanks and flowers addressed to everyone.
CREATE TABLE portraits (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK (json_valid(name)),
    filename TEXT NOT NULL,
    credit TEXT NOT NULL,
    license TEXT NOT NULL,
    license_url TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
ALTER TABLE quotes ADD COLUMN portrait_id INTEGER REFERENCES portraits(id);
ALTER TABLE categories ADD COLUMN description TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(description));

-- SQLite cannot drop NOT NULL from messages.person_id in place.
CREATE TABLE messages_new (
    id INTEGER PRIMARY KEY,
    person_id INTEGER REFERENCES people(id) ON DELETE CASCADE,
    author TEXT NOT NULL,
    relation TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    lang TEXT NOT NULL,
    consent_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'published', 'hidden')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO messages_new SELECT id, person_id, author, relation, text, lang, consent_text, status, created_at FROM messages;
DROP TABLE messages;
ALTER TABLE messages_new RENAME TO messages;
CREATE INDEX messages_status ON messages (status, person_id);

CREATE TABLE common_flowers (day TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
CREATE TABLE common_flower_visits (visitor TEXT PRIMARY KEY) WITHOUT ROWID;
DELETE FROM texts WHERE key = 'map.osm';
-- The narrator's words of the official page, not the President's.
DELETE FROM quotes WHERE lang = 'en' AND text LIKE 'Yet even after decades%';

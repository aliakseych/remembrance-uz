-- Version 4: photographs of people, parts of the name to sort by (filled in by app/db.py).
-- One photograph of a person. Hidden rows stay, so that an import does not bring back what was taken down.
-- Ids are never reused: browsers cache pictures by id.
CREATE TABLE photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL UNIQUE REFERENCES people(id) ON DELETE CASCADE,
    file TEXT NOT NULL,  -- name in data/photos without size and suffix, see app/photos.py
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    license TEXT NOT NULL,  -- 'unclear' if the source does not state it
    free INTEGER NOT NULL,  -- the licence lets anyone publish the photograph
    credit TEXT NOT NULL DEFAULT '',
    hidden INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE people ADD COLUMN surname TEXT NOT NULL DEFAULT '';
ALTER TABLE people ADD COLUMN given TEXT NOT NULL DEFAULT '';
ALTER TABLE people ADD COLUMN patronymic TEXT NOT NULL DEFAULT '';
ALTER TABLE people ADD COLUMN surname_ru TEXT NOT NULL DEFAULT '';
ALTER TABLE people ADD COLUMN given_ru TEXT NOT NULL DEFAULT '';
ALTER TABLE people ADD COLUMN patronymic_ru TEXT NOT NULL DEFAULT '';
ALTER TABLE people DROP COLUMN sort_name;

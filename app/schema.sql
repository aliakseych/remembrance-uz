-- Localised columns hold JSON: {"ru": "...", "uz_latn": "...", "uz_cyrl": "...", "uz_new": "...", "en": "..."}.
-- Any language may be missing; app/i18n.py picks the best available one.
-- Dates of birth and death are 'YYYY', 'YYYY-MM' or 'YYYY-MM-DD'.

CREATE TABLE categories (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL CHECK (json_valid(name)),
    description TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(description)),
    sensitive INTEGER NOT NULL DEFAULT 0,  -- belonging to it is special personal data
    sort INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE regions (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL CHECK (json_valid(name)),
    map_path TEXT NOT NULL DEFAULT '',
    sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE medals (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL CHECK (json_valid(name)),
    sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE memorials (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK (json_valid(name)),
    description TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(description)),
    region_id INTEGER REFERENCES regions(id),
    lat REAL,
    lon REAL,
    source_url TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK (json_valid(name)),
    rank TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(rank)),
    unit TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(unit)),
    cause TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(cause)),
    bio TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(bio)),
    birth TEXT,
    death TEXT,
    status TEXT NOT NULL DEFAULT 'fallen' CHECK (status IN ('fallen', 'veteran')),
    category_id INTEGER NOT NULL REFERENCES categories(id),
    region_id INTEGER REFERENCES regions(id),
    sources TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(sources)),  -- [{"title", "url"}]
    verification TEXT NOT NULL DEFAULT 'draft' CHECK (verification IN ('draft', 'verified', 'published')),
    legal_basis TEXT NOT NULL DEFAULT ''
        CHECK (legal_basis IN ('', 'heirs_consent', 'own_consent', 'official_publication')),
    legal_note TEXT NOT NULL DEFAULT '',
    search TEXT NOT NULL,
    -- Parts of the name to sort by, empty if unknown: Latin spelling, then Russian.
    surname TEXT NOT NULL DEFAULT '',
    given TEXT NOT NULL DEFAULT '',
    patronymic TEXT NOT NULL DEFAULT '',
    surname_ru TEXT NOT NULL DEFAULT '',
    given_ru TEXT NOT NULL DEFAULT '',
    patronymic_ru TEXT NOT NULL DEFAULT '',
    flowers INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX people_list ON people (verification, category_id, region_id);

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

CREATE TABLE person_medals (
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    medal_id INTEGER NOT NULL REFERENCES medals(id),
    PRIMARY KEY (person_id, medal_id)
) WITHOUT ROWID;

CREATE TABLE person_memorials (
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    memorial_id INTEGER NOT NULL REFERENCES memorials(id),
    PRIMARY KEY (person_id, memorial_id)
) WITHOUT ROWID;

CREATE TABLE documents (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    title TEXT NOT NULL CHECK (json_valid(title)),
    filename TEXT NOT NULL,
    mime TEXT NOT NULL,
    rights_note TEXT NOT NULL CHECK (rights_note <> ''),
    published INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX documents_person ON documents (person_id);

CREATE TABLE history (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    fields TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(fields)),  -- {field: [old, new]}, values stay in the admin panel
    note TEXT NOT NULL DEFAULT '',
    public INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX history_person ON history (person_id);

CREATE TABLE messages (
    id INTEGER PRIMARY KEY,
    person_id INTEGER REFERENCES people(id) ON DELETE CASCADE,  -- NULL: thanks to everyone
    author TEXT NOT NULL,
    relation TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    lang TEXT NOT NULL,
    consent_text TEXT NOT NULL,  -- the exact wording the author agreed to
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'published', 'hidden')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX messages_status ON messages (status, person_id);

CREATE TABLE suggestions (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('person', 'correction', 'removal')),
    person_id INTEGER REFERENCES people(id) ON DELETE SET NULL,
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    lang TEXT NOT NULL,
    submitter TEXT NOT NULL,
    contact TEXT NOT NULL,
    relation TEXT NOT NULL,
    consent_text TEXT NOT NULL,  -- the exact wording the submitter agreed to
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'approved', 'rejected')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at TEXT
);
CREATE INDEX suggestions_status ON suggestions (status);

-- Photographs shown next to quotes. Those of the people remembered on the site are in photos.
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

-- Shown only in the language the words were officially published in.
CREATE TABLE quotes (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    lang TEXT NOT NULL CHECK (lang IN ('ru', 'en', 'uz_latn', 'uz_cyrl', 'uz_new')),
    author TEXT NOT NULL,
    date TEXT NOT NULL,
    occasion TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL,
    portrait_id INTEGER REFERENCES portraits(id),
    active INTEGER NOT NULL DEFAULT 1
);

-- Edited interface strings and page texts; defaults live in app/locales.
CREATE TABLE texts (
    key TEXT NOT NULL,
    lang TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (key, lang)
) WITHOUT ROWID;

CREATE TABLE admin_sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) WITHOUT ROWID;

-- Flowers: visitor is HMAC(random salt of the day, address + browser). The salt and
-- rows are deleted soon after the day ends, only people.flowers remains.
CREATE TABLE flower_salt (day TEXT PRIMARY KEY, salt BLOB NOT NULL);
CREATE TABLE flower_visits (
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    visitor TEXT NOT NULL,
    PRIMARY KEY (person_id, visitor)
) WITHOUT ROWID;

-- Flowers laid for everyone at once.
CREATE TABLE common_flowers (day TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
CREATE TABLE common_flower_visits (visitor TEXT PRIMARY KEY) WITHOUT ROWID;

-- CSV files waiting for confirmation after a dry run.
CREATE TABLE imports (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

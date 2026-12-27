"""Reading and changing people records. Every change goes through save() or
set_verification(), which keep the search key and the correction history right."""
import json
import re
import sqlite3
from datetime import date

from . import photos
from .db import dumps
from .translit import UZBEK, fold, has_cyrillic, person_name, search_key, sort_keys

LOCALIZED = ("name", "rank", "unit", "cause", "bio")
PLAIN = ("birth", "death", "status", "category_id", "region_id", "sources", "legal_basis", "legal_note")
FIELDS = LOCALIZED + PLAIN
STATUSES = ("fallen", "veteran")
VERIFICATION = ("draft", "verified", "published")
LEGAL_BASES = ("", "heirs_consent", "own_consent", "official_publication")
PAGE_SIZE = 48


def parse_date(value: str) -> str | None:
    """Accept YYYY, YYYY-MM, YYYY-MM-DD and DD.MM.YYYY, MM.YYYY; raise ValueError otherwise."""
    value = value.strip()
    if not value:
        return None
    if "." in value:
        value = "-".join(reversed(value.split(".")))
    if not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", value, re.ASCII):
        raise ValueError(value)
    year, month, day = (list(map(int, value.split("-"))) + [1, 1])[:3]
    if date(year, month, day) > date.today() or year < 1800:
        raise ValueError(value)
    return value


def dates_in_order(birth: str | None, death: str | None) -> bool:
    """Compare only the precision both dates share."""
    if not birth or not death:
        return True
    size = min(len(birth), len(death))
    return birth[:size] <= death[:size]


def parse_sources(text: str) -> list[dict]:
    """One source per line: 'title | https://...', a bare title or a bare address."""
    sources = []
    for line in text.splitlines():
        title, _, url = (part.strip() for part in line.rpartition("|"))
        if not title:
            title, url = url, ""
        if title.startswith(("http://", "https://")) and not url:
            url = title
        if url and not re.match(r"https?://[^\s/]+", url):
            raise ValueError(url)
        if title:
            sources.append({"title": title, "url": url})
    return sources


def format_sources(stored: str) -> str:
    return "\n".join(s["title"] if s["url"] in ("", s["title"]) else f"{s['title']} | {s['url']}"
                     for s in json.loads(stored))


def _links(db, table: str, column: str, person_id: int) -> list[int]:
    return [r[0] for r in db.execute(f"SELECT {column} FROM {table} WHERE person_id = ? ORDER BY 1", (person_id,))]


def medal_ids(db, person_id: int) -> list[int]:
    return _links(db, "person_medals", "medal_id", person_id)


def memorial_ids(db, person_id: int) -> list[int]:
    return _links(db, "person_memorials", "memorial_id", person_id)


def _set_links(db, table: str, column: str, person_id: int, ids) -> None:
    db.execute(f"DELETE FROM {table} WHERE person_id = ?", (person_id,))
    db.executemany(f"INSERT INTO {table} (person_id, {column}) VALUES (?, ?)", [(person_id, i) for i in set(ids)])


def record(db, person_id: int, action: str, fields: dict | None = None, note: str = "", public: bool = False):
    db.execute("INSERT INTO history (person_id, action, fields, note, public) VALUES (?,?,?,?,?)",
               (person_id, action, dumps(fields or {}), note, public))


def save(db: sqlite3.Connection, data: dict, person_id: int | None = None,
         medals=(), memorials=(), note: str = "", action: str = "created") -> int:
    """Insert or update. `data` has every key of FIELDS: localised ones as dicts,
    sources as a list. New people are always drafts."""
    row = {f: dumps(data[f]) if f in LOCALIZED or f == "sources" else data[f] for f in FIELDS}
    row["search"] = search_key(data["name"])
    row |= sort_keys(data["name"])
    if person_id is None:
        cols = ", ".join(row)
        person_id = db.execute(f"INSERT INTO people ({cols}) VALUES ({', '.join(':' + c for c in row)})", row).lastrowid
        _set_links(db, "person_medals", "medal_id", person_id, medals)
        _set_links(db, "person_memorials", "memorial_id", person_id, memorials)
        record(db, person_id, action, note=note)
        return person_id

    old = db.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    changes = {f: [old[f], row[f]] for f in FIELDS if old[f] != row[f]}
    for field, before, after in (("medals", medal_ids(db, person_id), sorted(set(medals))),
                                 ("memorials", memorial_ids(db, person_id), sorted(set(memorials)))):
        if before != after:
            changes[field] = [before, after]
    if not changes:
        return person_id
    db.execute(f"UPDATE people SET {', '.join(f'{c} = :{c}' for c in row)}, updated_at = CURRENT_TIMESTAMP"
               " WHERE id = :id", row | {"id": person_id})
    _set_links(db, "person_medals", "medal_id", person_id, medals)
    _set_links(db, "person_memorials", "memorial_id", person_id, memorials)
    record(db, person_id, "updated", changes, note, public=old["verification"] == "published")
    return person_id


def publish_problems(db, person_id: int) -> list[str]:
    """Why a record may not be verified or published yet (messages for the admin)."""
    p = db.execute("SELECT p.*, c.sensitive FROM people p JOIN categories c ON c.id = p.category_id"
                   " WHERE p.id = ?", (person_id,)).fetchone()
    problems = []
    if not json.loads(p["sources"]):
        problems.append("Нужен хотя бы один источник.")
    has_cause = any(json.loads(p["cause"]).values())
    if (has_cause or p["sensitive"] or p["status"] == "veteran") and not (p["legal_basis"] and p["legal_note"]):
        why = ("указана причина гибели" if has_cause else
               "ветеран может быть жив" if p["status"] == "veteran" else
               "категория относится к особым персональным данным")
        problems.append(f"Нужны правовое основание и пояснение к нему: {why}.")
    return problems


def set_verification(db, person_id: int, state: str) -> list[str]:
    """Move a record between draft, verified and published; returns problems, if any."""
    old = db.execute("SELECT verification FROM people WHERE id = ?", (person_id,)).fetchone()[0]
    if state == old:
        return []
    if state != "draft" and (problems := publish_problems(db, person_id)):
        return problems
    db.execute("UPDATE people SET verification = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (state, person_id))
    action = state if state != "draft" else "unpublished" if old == "published" else "draft"
    record(db, person_id, action, public=state == "published")
    return []


def set_legal(db, person_id: int, basis: str, note: str, replace: bool) -> bool:
    """Set the legal basis; False if there already is one and it must stay."""
    old = db.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    if old["legal_basis"] and not replace:
        return False
    changes = {f: [old[f], new] for f, new in (("legal_basis", basis), ("legal_note", note)) if old[f] != new}
    if changes:
        db.execute("UPDATE people SET legal_basis = ?, legal_note = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                   (basis, note, person_id))
        record(db, person_id, "updated", changes, public=old["verification"] == "published")
    return True


def delete(db, person_id: int, suggestions: bool) -> list[str]:
    """Delete a record; returns its files inside the data folder, to be removed after the commit."""
    files = ["documents/" + r[0] for r in db.execute("SELECT filename FROM documents WHERE person_id = ?", (person_id,))]
    for row in db.execute("SELECT file FROM photos WHERE person_id = ?", (person_id,)):
        files += photos.files(row["file"])
    if suggestions:
        db.execute("DELETE FROM suggestions WHERE person_id = ?", (person_id,))
    db.execute("DELETE FROM people WHERE id = ?", (person_id,))
    return files


def find_duplicate(db, name: dict, birth: str | None, death: str | None) -> int | None:
    row = db.execute("SELECT id FROM people WHERE search = ? AND birth IS ? AND death IS ?",
                     (search_key(name), birth, death)).fetchone()
    return row[0] if row else None


def conditions(*, q: str = "", category: int | None = None, region: int | None = None, status: str = "",
               year: tuple | None = None, birth: tuple | None = None, medal: int | None = None,
               ranks: list | None = None, verification: str = "published", legal: str = "") -> tuple[str, list]:
    """WHERE clause over `people p` and its arguments. `year` of death and `birth` are the first and the
    last year, `ranks` stored values as from matching_ranks(), `legal` is missing or set."""
    where, args = ["1"], []
    for column, value in (("verification", verification), ("category_id", category), ("region_id", region),
                          ("status", status)):
        if value:
            where.append(f"p.{column} = ?")
            args.append(value)
    if medal:
        where.append("EXISTS (SELECT 1 FROM person_medals x WHERE x.person_id = p.id AND x.medal_id = ?)")
        args.append(medal)
    if legal:
        where.append("p.legal_basis = ''" if legal == "missing" else "p.legal_basis <> ''")
    for column, years in (("death", year), ("birth", birth)):
        if years:
            where.append(f"substr(p.{column}, 1, 4) BETWEEN ? AND ?")
            args += years
    if ranks is not None:
        where.append(f"p.rank IN ({', '.join('?' * len(ranks))})")
        args += ranks
    if q:
        # fold() leaves only letters and digits, so there are no LIKE wildcards to escape.
        words = fold(q).split()
        where += ["p.search LIKE ?"] * len(words) or ["0"]
        args += [f"% {w}%" for w in words]
    return " AND ".join(where), args


def year_range(text: str) -> tuple[str, str] | None:
    """First and last year out of "1943" or "1941-1945", None for anything else."""
    match = re.fullmatch(r"(\d{4})(?:\s*[-–—]\s*(\d{4}))?", text.strip(), re.ASCII)
    return tuple(sorted((match[1], match[2] or match[1]))) if match else None


_SHORT_RANKS = {"ml": "mladshiy", "st": "starshiy", "gv": "gvardii"}


def _rank_words(text: str) -> list[str]:
    return [_SHORT_RANKS.get(word, word) for word in fold(text).split()]


def ranks(db) -> list[str]:
    """Stored ranks of published people, the most frequent first."""
    return [r[0] for r in db.execute("SELECT rank FROM people WHERE verification = 'published' AND rank <> '{}'"
                                     " GROUP BY rank ORDER BY count(*) DESC, rank")]


def matching_ranks(db, text: str) -> list[str]:
    """Stored ranks with every word of `text`, in any alphabet and with usual abbreviations."""
    wanted = _rank_words(text)
    return [stored for stored in ranks(db) if wanted and any(
        all(any(w.startswith(q) for w in words) for q in wanted)
        for words in map(_rank_words, json.loads(stored).values()))]


SORTS = {"surname": ("surname", "given", "patronymic"), "first": ("given", "surname", "patronymic"),
         "patronymic": ("patronymic", "surname", "given")}


def order(sort: str = "surname", lang: str = "uz_latn") -> str:
    """ORDER BY over `people p` in the alphabet of the language; an unknown part comes last."""
    suffix = "_ru" if lang in ("ru", "uz_cyrl") else ""
    first, *others = (f"p.{part}{suffix}" for part in SORTS[sort])
    return ", ".join((f"{first} = ''", first, *others, "p.id"))


def query(db, page: int = 1, size: int = PAGE_SIZE, sort: str = "surname", lang: str = "uz_latn",
          **filters) -> tuple[list[sqlite3.Row], int]:
    """One page of people and the total number of matches; `filters` as in conditions()."""
    condition, args = conditions(**filters)
    total = db.execute(f"SELECT count(*) FROM people p WHERE {condition}", args).fetchone()[0]
    rows = db.execute(f"{_DETAILED} WHERE {condition} ORDER BY {order(sort, lang)} LIMIT ? OFFSET ?",
                      (*args, size, (page - 1) * size)).fetchall()
    return rows, total


_DETAILED = ("SELECT p.*, c.name AS category_name, c.slug AS category_slug, r.name AS region_name,"
             " r.slug AS region_slug, " + photos.COLUMNS + " FROM people p JOIN categories c ON c.id = p.category_id"
             " LEFT JOIN regions r ON r.id = p.region_id LEFT JOIN photos ph ON ph.person_id = p.id AND NOT ph.hidden")


def published(db, person_id: int) -> sqlite3.Row | None:
    return db.execute(_DETAILED + " WHERE p.id = ? AND p.verification = 'published'", (person_id,)).fetchone()


def medals_of(db, person_id: int) -> list[sqlite3.Row]:
    return db.execute("SELECT m.slug, m.name FROM medals m JOIN person_medals x ON x.medal_id = m.id"
                      " WHERE x.person_id = ? ORDER BY m.sort", (person_id,)).fetchall()


def memorials_of(db, person_id: int) -> list[sqlite3.Row]:
    return db.execute("SELECT m.* FROM memorials m JOIN person_memorials x ON x.memorial_id = m.id"
                      " WHERE x.person_id = ? AND m.active ORDER BY m.id", (person_id,)).fetchall()


def documents_of(db, person_id: int) -> list[sqlite3.Row]:
    """Published documents only."""
    return db.execute("SELECT * FROM documents WHERE person_id = ? AND published ORDER BY id", (person_id,)).fetchall()


_COUNT_JOINS = {
    "categories": "people p ON p.category_id = g.id",
    "regions": "people p ON p.region_id = g.id",
    "medals": "(person_medals x JOIN people p ON p.id = x.person_id) ON x.medal_id = g.id",
}


def counted(db, table: str, where: str = "1", order: str = "g.sort, g.id") -> list[sqlite3.Row]:
    """Categories, regions or medals, each with its number `n` of published people."""
    return db.execute(
        f"SELECT g.*, count(p.id) AS n FROM {table} g LEFT JOIN {_COUNT_JOINS[table]} AND p.verification = 'published'"
        f" WHERE {where} GROUP BY g.id ORDER BY {order}").fetchall()


def statistics(db) -> dict:
    """Numbers of published people for the statistics page and the API."""
    total, no_region, no_year = db.execute(
        "SELECT count(*), coalesce(sum(region_id IS NULL), 0), coalesce(sum(death IS NULL), 0) FROM people"
        " WHERE verification = 'published'").fetchone()
    return {
        "total": total, "no_region": no_region, "no_year": no_year,
        "by_category": counted(db, "categories", order="n DESC, g.sort"),
        "by_region": counted(db, "regions", order="n DESC, g.sort"),
        "years": db.execute("SELECT substr(death, 1, 4) AS year, count(*) AS n FROM people WHERE verification ="
                            " 'published' AND death IS NOT NULL GROUP BY year ORDER BY year").fetchall(),
        "statuses": dict(db.execute("SELECT status, count(*) FROM people WHERE verification = 'published'"
                                    " GROUP BY status").fetchall()),
    }


def display_name(stored: str) -> str:
    """Name for the (Russian) admin panel."""
    return person_name(json.loads(stored), "ru")


def sources_from_visitor(text: str) -> list[dict]:
    """Sources typed by a visitor: never an error, an odd line stays plain text."""
    sources = []
    for line in filter(None, map(str.strip, text.splitlines())):
        try:
            sources += parse_sources(line)
        except ValueError:
            sources.append({"title": line, "url": ""})
    return sources


def language_of(text: str, lang: str) -> str:
    """Language key for text a visitor typed on the `lang` version of the site."""
    if has_cyrillic(text):
        return "uz_cyrl" if lang in UZBEK or re.search("[ЎўҚқҒғҲҳ]", text) else "ru"
    if lang == "uz_new" or re.search("[ŞşÇçĞğÖö]", text):
        return "uz_new"
    return "en" if lang == "en" else "uz_latn"


def from_suggestion(suggestion: sqlite3.Row) -> dict:
    """Data for save() out of an approved suggestion."""
    payload = json.loads(suggestion["payload"])

    def localized(value):
        return {language_of(value, suggestion["lang"]): value} if value else {}

    return {
        "name": localized(payload["name"]), "rank": localized(payload["rank"]), "unit": {},
        "cause": localized(payload["cause"]), "bio": localized(payload["story"]),
        "birth": payload["birth"], "death": payload["death"], "status": payload["status"],
        "category_id": payload["category_id"], "region_id": payload["region_id"],
        "sources": sources_from_visitor(payload["sources"]), "legal_basis": "",
        "legal_note": f"Заявка № {suggestion['id']} от {suggestion['created_at'][:10]}: "
                      f"отправитель: {suggestion['relation']}. Форма принята, согласие наследников не проверено.",
    }

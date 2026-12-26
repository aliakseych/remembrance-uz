"""Bulk import of people from CSV. Imported people are always drafts."""
import csv
import io
import json
from dataclasses import dataclass, field

from . import people
from .translit import LANGS, search_key

LOCALIZED_COLUMNS = {f"{f}_{lang}": (f, lang) for f in people.LOCALIZED for lang in LANGS}
COLUMNS = ("birth", "death", "status", "category", "region", "medals", "memorials", "sources",
           "legal_basis", "legal_note")
HEADER = [c for c in LOCALIZED_COLUMNS if c.startswith("name_")] + list(COLUMNS) + \
         [c for c in LOCALIZED_COLUMNS if not c.startswith("name_")]
MAX_ROWS = 5000


@dataclass
class Row:
    line: int
    title: str = ""
    data: dict = field(default_factory=dict)
    medals: list = field(default_factory=list)
    memorials: list = field(default_factory=list)
    errors: list = field(default_factory=list)


class CsvError(Exception):
    """The file as a whole cannot be read."""


def decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise CsvError("Не удалось прочитать файл. Сохраните его в кодировке UTF-8.")


def template() -> str:
    """Header line only, with a BOM so that Excel opens it as UTF-8."""
    return "\ufeff" + ",".join(HEADER) + "\r\n"


def parse(db, text: str) -> list[Row]:
    first_line = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first_line.count)
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        header = [h.strip() for h in reader.fieldnames or []]
        reader.fieldnames = header
        if unknown := sorted(set(header) - set(HEADER)):
            raise CsvError(f"Неизвестные столбцы: {', '.join(unknown)}. Возьмите заголовки из шаблона.")
        if "category" not in header or not any(h.startswith("name_") for h in header):
            raise CsvError("Нужны столбец category и хотя бы один столбец name_….")
        lookup = {t: {r["slug"]: r["id"] for r in db.execute(f"SELECT id, slug FROM {t}")}
                  for t in ("categories", "regions", "medals")}
        lookup["memorials"] = {str(r["id"]): r["id"] for r in db.execute("SELECT id FROM memorials")}
        seen, rows = {}, []
        for raw in reader:
            if len(rows) == MAX_ROWS:
                raise CsvError(f"В файле больше {MAX_ROWS} строк. Разделите его на части.")
            row = Row(reader.line_num)
            if None in raw:
                row.errors.append("лишние значения: проверьте кавычки и разделители")
            _fill(db, row, {h: (raw.get(h) or "").strip() for h in HEADER}, lookup, seen)
            rows.append(row)
    except csv.Error as e:
        raise CsvError(f"Ошибка в строке {reader.line_num}: {e}") from e
    if not rows:
        raise CsvError("В файле нет строк с данными.")
    return rows


def _fill(db, row: Row, raw: dict, lookup: dict, seen: dict) -> None:
    data = {f: {} for f in people.LOCALIZED}
    for column, (name, lang) in LOCALIZED_COLUMNS.items():
        if raw[column]:
            data[name][lang] = raw[column]
    if data["name"]:
        row.title = people.display_name(json.dumps(data["name"]))
    else:
        row.errors.append("нет имени")

    for f in ("birth", "death"):
        try:
            data[f] = people.parse_date(raw[f])
        except ValueError:
            data[f] = None
            row.errors.append(f"{f}: неверная дата «{raw[f]}»")
    if not people.dates_in_order(data["birth"], data["death"]):
        row.errors.append("дата смерти раньше даты рождения")

    data["status"] = raw["status"] or "fallen"
    if data["status"] not in people.STATUSES:
        row.errors.append(f"status: «{raw['status']}», допустимо fallen или veteran")
    data["legal_basis"], data["legal_note"] = raw["legal_basis"], raw["legal_note"]
    if data["legal_basis"] not in people.LEGAL_BASES:
        row.errors.append(f"legal_basis: «{raw['legal_basis']}», допустимо {', '.join(people.LEGAL_BASES[1:])}")

    def find(table, column, slug):
        if slug not in lookup[table]:
            row.errors.append(f"{column}: нет значения «{slug}» в справочнике")
        return lookup[table].get(slug)

    data["category_id"] = find("categories", "category", raw["category"])
    data["region_id"] = find("regions", "region", raw["region"]) if raw["region"] else None
    row.medals = [find("medals", "medals", s.strip()) for s in raw["medals"].split(";") if s.strip()]
    row.memorials = [find("memorials", "memorials", s.strip()) for s in raw["memorials"].split(";") if s.strip()]
    try:
        data["sources"] = people.parse_sources(raw["sources"].replace(";;", "\n"))
    except ValueError as e:
        data["sources"] = []
        row.errors.append(f"sources: неверный адрес «{e}»")

    if data["name"]:
        key = (search_key(data["name"]), data["birth"], data["death"])
        if key in seen:
            row.errors.append(f"повтор строки {seen[key]}")
        elif duplicate := people.find_duplicate(db, data["name"], data["birth"], data["death"]):
            row.errors.append(f"такой человек уже есть: запись № {duplicate}")
        seen.setdefault(key, row.line)
    row.data = data


def store(db, rows: list[Row]) -> int:
    valid = [r for r in rows if not r.errors]
    for r in valid:
        people.save(db, r.data, medals=r.medals, memorials=r.memorials, action="imported")
    return len(valid)

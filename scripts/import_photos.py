"""Add photographs of people from manifests made by collectors.

    python -m scripts.import_photos /photos            every set in the folder, or one set
    python -m scripts.import_photos /photos --dry-run  only report

A set is a folder with manifest.csv (name_ru, birth, death, category, person_source_url, image_file,
image_url, licence, credit) and its pictures. A photograph goes to the one person whose record names the
same source page, else to the one with the same name and date of birth. Anything doubtful is skipped
and reported. Running it again changes nothing; a hidden photograph is never replaced."""
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote

from app import db as database
from app import people, photos
from app.config import load_settings
from app.translit import LANGS, fold, person_name

COLUMNS = {"name_ru", "birth", "death", "person_source_url", "image_file", "image_url", "licence", "credit"}


class Skip(Exception):
    """Why a row of a manifest was not used."""


def same_page(url: str) -> str:
    """One form for the addresses of one page."""
    url = re.sub(r"^https?://(www\.)?", "", unquote(url.strip()))
    if url.startswith("t.me/"):
        url = url.replace("t.me/s/", "t.me/", 1).partition("?")[0]
    return url.rstrip("/")


def agree(a: str | None, b: str | None) -> bool:
    """Dates do not contradict each other as far as both are known."""
    return not a or not b or a.startswith(b) or b.startswith(a)


class People:
    def __init__(self, db):
        self.by_page, self.by_name = defaultdict(set), defaultdict(set)
        self.rows = {}
        for row in db.execute("SELECT id, name, birth, death, sources FROM people"):
            self.rows[row["id"]] = row
            name = json.loads(row["name"])
            for lang in LANGS:
                self.by_name[self.key(person_name(name, lang))].add(row["id"])
            for source in json.loads(row["sources"]):
                if source["url"]:
                    self.by_page[same_page(source["url"])].add(row["id"])

    @staticmethod
    def key(name: str) -> str:
        """Same words in any order and alphabet."""
        return " ".join(sorted(fold(name).split()))

    def find(self, entry: dict) -> int:
        try:
            birth, death = people.parse_date(entry["birth"]), people.parse_date(entry["death"])
        except ValueError as e:
            raise Skip(f"неверная дата «{e}»") from e

        def fits(i):
            return agree(self.rows[i]["birth"], birth) and agree(self.rows[i]["death"], death)

        named = self.by_name.get(self.key(entry["name_ru"]), set()) if entry["name_ru"] else set()
        on_page = self.by_page.get(same_page(entry["person_source_url"]), set()) if entry["person_source_url"] else set()
        if on_page:
            found = {i for i in on_page & named if fits(i)}
            if not found and len(on_page) == 1:
                # A page about one person may spell the name differently, but not name somebody else.
                words = set(fold(entry["name_ru"]).split())
                found = {i for i in on_page if fits(i) and len(words & self.words(i)) >= min(2, len(words))}
            if not found:
                raise Skip("страница есть в базе, но имя или даты не совпадают")
        else:
            found = {i for i in named if fits(i) and birth and self.rows[i]["birth"]}
            if not found:
                raise Skip("нет записи с такой страницей или с таким именем и датой рождения")
        if len(found) > 1:
            raise Skip(f"подходит несколько записей: {', '.join(map(str, sorted(found)))}")
        return found.pop()

    def words(self, person_id: int) -> set[str]:
        name = json.loads(self.rows[person_id]["name"])
        return {w for lang in LANGS for w in fold(person_name(name, lang)).split()}


def picture(folder: Path, name: str) -> Path:
    for path in (folder / name, folder / "img" / name):
        if name and path.is_file() and path.resolve().is_relative_to(folder.resolve()):
            return path
    raise Skip(f"нет файла «{name}»")


def read(folder: Path) -> list[dict]:
    with open(folder / "manifest.csv", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if missing := COLUMNS - set(reader.fieldnames or ()):
            raise SystemExit(f"{folder.name}: нет столбцов {', '.join(sorted(missing))}")
        return [{k: (v or "").strip() for k, v in row.items() if k} | {"line": reader.line_num} for row in reader]


def add(db, settings, entry: dict, person_id: int, content: bytes, dry_run: bool) -> str:
    """Returns what happened, as a line of the summary."""
    license = entry["licence"] or "unclear"
    free = photos.is_free(license)
    old = db.execute("SELECT hidden, free FROM photos WHERE person_id = ?", (person_id,)).fetchone()
    if old and old["hidden"]:
        return "скрыта редактором, не тронута"
    if old and (old["free"] or not free):
        return "у человека уже есть фотография"
    if re.match("CC[ -]BY", license, re.I) and not entry["credit"]:
        raise Skip(f"лицензия {license} требует указать автора")
    source = entry["person_source_url"] or entry["image_url"]
    if not re.match(r"https?://[^\s/]+", source):
        raise Skip("нет адреса страницы, откуда взят снимок")
    try:
        if dry_run:
            photos.render(content)
        else:
            photos.store(db, settings.data_dir, person_id, content, source_url=source, license=license,
                         credit=entry["credit"][:photos.CREDIT_LIMIT])
            with db:
                people.record(db, person_id, "photo", note=source)
    except ValueError as e:
        raise Skip(str(e)) from e
    return "заменена на свободную" if old else "добавлена"


def run(db, settings, folder: Path, dry_run: bool = False) -> tuple[Counter, list[str]]:
    sets = [folder] if (folder / "manifest.csv").is_file() else sorted(p.parent for p in folder.glob("*/manifest.csv"))
    if not sets:
        raise SystemExit(f"В папке {folder} нет manifest.csv")
    index, matched, skipped, used = People(db), [], [], defaultdict(set)

    def skip(source, entry, reason):
        skipped.append(f"{source.name}:{entry['line']} {entry['name_ru']}: {reason}")

    for source in sets:
        for entry in read(source):
            try:
                person_id, path = index.find(entry), picture(source, entry["image_file"])
            except Skip as e:
                skip(source, entry, e)
                continue
            digest = hashlib.sha256(path.read_bytes()).digest()
            used[digest].add(person_id)
            matched.append((source, entry, person_id, path, digest))
    summary = Counter()
    for source, entry, person_id, path, digest in matched:
        try:
            if len(used[digest]) > 1:
                raise Skip("тот же снимок указан у других людей")
            summary[add(db, settings, entry, person_id, path.read_bytes(), dry_run)] += 1
        except Skip as e:
            skip(source, entry, e)
    return summary, skipped


def main():
    folders = [a for a in sys.argv[1:] if not a.startswith("-")]
    if len(folders) != 1 or set(sys.argv[1:]) - {*folders, "--dry-run"}:
        raise SystemExit(__doc__)
    settings = load_settings()
    database.init(settings)
    db = database.connect(settings.db_path)
    dry_run = "--dry-run" in sys.argv
    summary, skipped = run(db, settings, Path(folders[0]), dry_run)
    db.close()
    for line in skipped:
        print("пропущено", line)
    print("Проверка, ничего не записано." if dry_run else "Готово.")
    for what, n in summary.most_common():
        print(f"{what}: {n}")
    print(f"пропущено: {len(skipped)}")


if __name__ == "__main__":
    main()

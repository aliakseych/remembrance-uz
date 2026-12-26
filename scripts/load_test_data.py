"""Fill a LOCAL database with invented records for previewing the site.

    python -m scripts.load_test_data            add TEST records
    python -m scripts.load_test_data --remove   delete them again

Every name, memorial place and message starts with TEST. Nothing here
describes a real person. The site never runs this script by itself.
"""
import sys

from app import db as database
from app import people
from app.config import load_settings
from app.db import dumps

COUNT = 40
GIVEN = ["Oʻktam", "Gʻayrat", "Shuhrat", "Choʻlpon", "Yoʻlchi", "Eʼzoza", "Hikmat", "Qobil"]
FAMILY = ["Namunayev", "Sinovov", "Misolov", "Tajribayev", "Andozayev"]
NOTE = {"ru": "Тестовая запись для проверки сайта. Не относится к реальному человеку.",
        "uz_latn": "Saytni tekshirish uchun sinov yozuvi. Haqiqiy insonga tegishli emas.",
        "uz_cyrl": "Сайтни текшириш учун синов ёзуви. Ҳақиқий инсонга тегишли эмас.",
        "en": "A test record for checking the website. It does not describe a real person."}


def ids(db, table):
    return [r[0] for r in db.execute(f"SELECT id FROM {table} ORDER BY sort, id")]


def remove(db):
    db.execute("DELETE FROM suggestions WHERE submitter LIKE 'TEST %'")
    db.execute("DELETE FROM people WHERE name LIKE '{\"uz_latn\": \"TEST %'")
    db.execute("DELETE FROM memorials WHERE name LIKE '{\"ru\": \"TEST %'")


def add(db):
    categories, regions, medals = ids(db, "categories"), ids(db, "regions"), ids(db, "medals")
    tashkent = db.execute("SELECT id FROM regions WHERE slug = 'tashkent'").fetchone()
    samarkand = db.execute("SELECT id FROM regions WHERE slug = 'samarkand'").fetchone()
    memorials = [
        db.execute("INSERT INTO memorials (name, description, region_id, lat, lon) VALUES (?,?,?,?,?)",
                   (dumps({"ru": f"TEST Место памяти {n}", "uz_latn": f"TEST Xotira joyi {n}"}), dumps(NOTE),
                    region and region[0], lat, lon)).lastrowid
        for n, region, lat, lon in ((1, tashkent, 41.311, 69.280), (2, samarkand, 39.655, 66.960))]
    for i in range(COUNT):
        veteran = i % 13 == 5
        birth, death = 1900 + i * 7 % 85, None
        if not veteran:
            death = min(birth + 20 + i % 30, 2025)
        name = f"TEST {FAMILY[i % len(FAMILY)]} {GIVEN[i % len(GIVEN)]} {i + 1}"
        person_id = people.save(db, {
            "name": {"uz_latn": name},
            "rank": {"ru": "Тестовое звание", "uz_latn": "Sinov unvoni", "en": "Test rank"},
            "unit": {}, "cause": NOTE if not veteran else {}, "bio": NOTE,
            "birth": str(birth) if i % 3 else f"{birth}-{i % 12 + 1:02}-{i % 28 + 1:02}",
            "death": death and (f"{death}-{i * 5 % 12 + 1:02}-{i * 3 % 28 + 1:02}" if i % 4 else str(death)),
            "status": "veteran" if veteran else "fallen",
            "category_id": categories[i % len(categories)], "region_id": regions[i * i % len(regions)],
            "sources": [{"title": "TEST источник", "url": "https://example.org/"}],
            "legal_basis": "official_publication", "legal_note": "TEST",
        }, medals=[medals[i % len(medals)]] if i % 2 else [], memorials=[memorials[i % 2]] if i % 5 == 0 else [])
        if i % 8 != 7:  # some stay drafts
            people.set_verification(db, person_id, "verified")
            people.set_verification(db, person_id, "published")
        if i % 6 == 0:
            db.execute("INSERT INTO messages (person_id, author, relation, text, lang, consent_text, status)"
                       " VALUES (?,?,?,?,?,?,?)",
                       (person_id, "TEST автор", "тестовая связь", "TEST. " + NOTE["ru"], "ru", "TEST",
                        "published" if i % 12 == 0 else "new"))


def main():
    settings = load_settings()
    database.init(settings)
    db = database.connect(settings.db_path)
    with db:
        remove(db)
        if "--remove" not in sys.argv:
            add(db)
    db.close()


if __name__ == "__main__":
    main()

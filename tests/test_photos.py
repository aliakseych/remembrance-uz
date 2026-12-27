import csv
import io
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from scripts import import_photos

from app.main import create_app
from app.translit import name_parts


def picture(color="red", size=(1200, 1600), kind="JPEG"):
    exif = Image.Exif()
    exif[0x010E] = "SECRET-PLACE"
    Image.new("RGB", size, color).save(out := io.BytesIO(), kind, exif=exif)
    return out.getvalue()


def upload(admin, person, license="CC BY-SA 4.0", content=None, **fields):
    values = {"action": "upload", "credit": "Автор снимка", "source_url": "https://example.org/photo", "license": license,
              "confirmed": "1"} | fields
    return admin.post(f"/people/{person}/photo", values, files={"file": ("a.jpg", content or picture())})


@pytest.fixture
def open_client(settings):
    """A visitor of the same site with SHOW_UNCLEARED_PHOTOS=true."""
    return TestClient(create_app(replace(settings, show_uncleared_photos=True)), base_url="https://testserver")


def everywhere(client, person, photo):
    """In which public places the photograph can be seen."""
    pages = {"file": client.get(f"/photo/large/{photo}.webp").status_code == 200,
             "person": f"/photo/large/{photo}.webp" in client.get(f"/ru/person/{person}").text,
             "wall": f"/photo/medium/{photo}.webp" in client.get("/ru/photos").text,
             "data": [person, photo] in [p[:2] for p in client.get("/ru/photos.json").json()],
             "card": client.get(f"/ru/photos/{person}").status_code == 200,
             "api": bool((client.get(f"/api/v1/people/{person}").json().get("photo")))}
    return {k for k, seen in pages.items() if seen}


def test_free_photo_is_public_with_its_person_and_until_hidden(admin, client, settings):
    person = admin.person(name__ru="Синовов Уктам")
    assert upload(admin, person).status_code == 303
    assert everywhere(client, person, 1) == set()  # a draft
    assert admin.get("/photos/1").status_code == 200
    admin.publish(person)
    assert everywhere(client, person, 1) == {"file", "person", "wall", "data", "card", "api"}
    assert "Автор снимка" in client.get(f"/ru/person/{person}").text
    assert client.get("/api/v1/people").json()["items"][0]["photo"] == {
        "url": "https://testserver/photo/large/1.webp", "license": "CC BY-SA 4.0", "credit": "Автор снимка",
        "source_url": "https://example.org/photo"}
    large = client.get("/photo/large/1.webp").content
    assert Image.open(io.BytesIO(large)).size == (600, 800) and b"SECRET-PLACE" not in large

    admin.post(f"/people/{person}/photo", {"action": "hide"})
    assert everywhere(client, person, 1) == set()
    assert admin.post(f"/people/{person}/photo", {"action": "show"}).status_code == 422
    admin.post(f"/people/{person}/delete")
    assert list(settings.photos_dir.iterdir()) == []


@pytest.mark.parametrize("license", ["", "unclear", "CC BY-NC 4.0", "CC-BY-ND 4.0"])
def test_uncleared_photo_needs_the_setting_and_never_reaches_the_api(admin, client, open_client, license):
    person = admin.person()
    admin.publish(person)
    assert upload(admin, person, license).status_code == 303
    assert everywhere(client, person, 1) == set()
    assert everywhere(open_client, person, 1) == {"file", "person", "wall", "data", "card"}
    assert "Условия использования снимка не указаны" in open_client.get(f"/ru/person/{person}").text


def test_replaced_photo_gets_a_new_address_and_leaves_no_files(admin, client, settings):
    person = admin.person()
    admin.publish(person)
    upload(admin, person)
    upload(admin, person, content=picture("blue"))
    assert client.get("/photo/small/1.webp").status_code == 404 and client.get("/photo/small/2.webp").status_code == 200
    assert len(list(settings.photos_dir.iterdir())) == 3
    admin.post(f"/people/{person}/photo", {"action": "delete"})
    assert list(settings.photos_dir.iterdir()) == []


def test_bad_uploads_are_refused(admin, settings):
    person = admin.person()
    admin.publish(person)
    assert upload(admin, person, content=b"\xff\xd8\xff broken").status_code == 422
    assert upload(admin, person, credit="").status_code == 422
    assert upload(admin, person, confirmed="").status_code == 422
    assert upload(admin, person, source_url="javascript:alert(1)").status_code == 422
    assert list(settings.photos_dir.iterdir()) == []


def test_wall_is_filtered_by_category(admin, client):
    first, second = admin.person(category_id="1"), admin.person(name__uz_latn="Misolov Anvar", category_id="4")
    for person in (first, second):
        admin.publish(person)
        upload(admin, person)
    slug = client.get(f"/api/v1/people/{second}").json()["category"]["slug"]
    assert [p[0] for p in client.get("/ru/photos.json", params={"category": slug}).json()] == [second]
    page = client.get("/ru/photos", params={"category": slug}).text
    assert f"/ru/person/{second}" in page and f"/ru/person/{first}" not in page


FIELDS = ("name_ru", "birth", "death", "category", "person_source_url", "image_file", "image_url", "licence", "credit")


@pytest.fixture
def make_set(tmp_path_factory):
    def make(*rows):
        folder = tmp_path_factory.mktemp("set")
        (folder / "img").mkdir()
        with open(folder / "manifest.csv", "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, FIELDS)
            writer.writeheader()
            for n, row in enumerate(rows):
                (folder / f"img/{n}.jpg").write_bytes(picture((n * 9 % 256, 0, 0), (300, 400)))
                writer.writerow({"image_file": f"img/{n}.jpg", "image_url": "https://example.org/i", "licence": "unclear"} | row)
        return folder
    return make


def test_import_matches_the_page_then_name_and_birth_and_skips_doubt(admin, db, settings, make_set):
    page = "https://ru.wikipedia.org/wiki/%D0%90"
    one = admin.person(name__ru="Синовов Уктам Олимович", birth="1920", sources=f"Книга | {page}")
    shared = [admin.person(name__uz_cyrl=name, name__uz_latn="", sources="Канал | https://t.me/x/5") for name in ("Умбаров Актам", "Мисолов Анвар")]
    twins = [admin.person(name__ru="Иванов Иван", name__uz_latn="", birth="1921", death=d) for d in ("1941", "1942")]
    folder = make_set(
        {"name_ru": "Уктам Синовов", "person_source_url": "http://ru.wikipedia.org/wiki/А/"},
        {"name_ru": "Умбаров Актам", "person_source_url": "https://t.me/s/x/5?before=9"},
        {"name_ru": "Петров Петр", "person_source_url": page},
        {"name_ru": "Иванов Иван", "birth": "1921"},
        {"name_ru": "Мисолов Анвар"},
        {"name_ru": "Иванов Иван", "birth": "1921-05-01", "death": "1942"},
        {"name_ru": "Мисолов Анвар", "person_source_url": "https://t.me/x/5", "image_file": "../../etc/passwd"})
    summary, skipped = import_photos.run(db, settings, folder, dry_run=True)
    assert summary == {"добавлена": 3} and not list(settings.photos_dir.iterdir())
    summary, skipped = import_photos.run(db, settings, folder)
    assert summary == {"добавлена": 3}
    assert {r[0] for r in db.execute("SELECT person_id FROM photos")} == {one, shared[0], twins[1]}
    assert [s.split(" ")[0].rpartition(":")[2] for s in sorted(skipped)] == ["4", "5", "6", "8"]
    assert import_photos.run(db, settings, folder)[0] == {"у человека уже есть фотография": 3}


def test_import_keeps_takedowns_prefers_free_and_drops_shared_pictures(admin, db, settings, make_set):
    hidden, unclear = (admin.person(name__ru=n, birth="1920") for n in ("Синовов Уктам", "Мисолов Анвар"))
    rows = [{"name_ru": n, "birth": "1920"} for n in ("Синовов Уктам", "Мисолов Анвар")]
    import_photos.run(db, settings, make_set(*rows))
    admin.post(f"/people/{hidden}/photo", {"action": "hide"})
    free = [r | {"licence": "CC-BY 4.0", "credit": "Автор"} for r in rows]
    assert import_photos.run(db, settings, make_set(*free))[0] == {"скрыта редактором, не тронута": 1, "заменена на свободную": 1}
    assert [tuple(r) for r in db.execute("SELECT person_id, hidden, free FROM photos ORDER BY person_id")] == [
        (hidden, 1, 0), (unclear, 0, 1)]

    for name in ("Первый Анвар", "Второй Анвар"):
        admin.person(name__ru=name, birth="1930")
    summary, skipped = import_photos.run(db, settings, make_set(
        *({"name_ru": n, "birth": "1930", "image_file": "img/0.jpg"} for n in ("Первый Анвар", "Второй Анвар"))))
    assert not summary and len(skipped) == 2


@pytest.mark.parametrize("name, parts", [
    ({"ru": "Хушнаев Амиркул Хадайбердиевич"}, ("Хушнаев", "Амиркул", "Хадайбердиевич")),
    ({"uz_latn": "Aman Tursinbayevich Eshanov"}, ("Eshanov", "Aman", "Tursinbayevich")),
    ({"uz_latn": "Nabijon Davronov"}, ("Davronov", "Nabijon", "")),
    ({"ru": "Ахмедов Тухтасин"}, ("Ахмедов", "Тухтасин", "")),
    ({"ru": "Момышулы Бауыржан"}, ("Момышулы", "Бауыржан", "")),
    ({"uz_latn": "Abdurauf Fitrat"}, ("Fitrat", "Abdurauf", "")),
    ({"uz_latn": "Tulkiboyev Ziyodulla Majid Oʻgʻli"}, ("Tulkiboyev", "Ziyodulla", "Majid Oʻgʻli")),
    ({"uz_latn": "Abduganiyev Maxmat Umaljon-Uli"}, ("Abduganiyev", "Maxmat", "Umaljon-Uli")),
    ({"ru": "Ким Олег Григорьевич"}, ("Ким", "Олег", "Григорьевич")),
    ({"ru": "Рускевич Валерий Владимирович"}, ("Рускевич", "Валерий", "Владимирович")),
    ({"uz_latn": "Choʻlpon"}, ("Choʻlpon", "", "")),
])
def test_name_parts(name, parts):
    assert name_parts(name, next(iter(name))) == parts


def test_names_sort_by_any_part_and_filter_by_years_rank_and_medal(admin, client, db):
    def add(name, birth, death, rank="", **more):
        person = admin.person(name__uz_latn="", name__ru=name, birth=birth, death=death, rank__ru=rank, **more)
        admin.publish(person)
        return person

    medal = db.execute("SELECT id, slug FROM medals LIMIT 1").fetchone()
    a = add("Гусев Борис Яковлевич", "1920", "1941", "Мл. сержант", medals=str(medal["id"]))
    b = add("Вагин Захар", "1925-01-02", "1943-05-09", "Капитан")
    c = add("Анвар Хакимов", "1930", "1981", "Гвардии рядовой")

    def listed(query="", lang="ru"):
        text = client.get(f"/{lang}/people?{query}").text
        ids = [i for i in (a, b, c) if f'/person/{i}"' in text]
        return sorted(ids, key=lambda i: text.index(f'/person/{i}"'))

    assert listed() == listed("view=table") == [b, a, c]
    assert listed("sort=first") == [c, a, b]
    assert listed("sort=patronymic") == [a, b, c]  # unknown patronymics come last
    assert listed("year=1941-1943") == listed("year=1943–1941") == [b, a]
    assert listed("year=1943") == [b] and listed("birth=1930") == [c]
    assert listed("rank=младший+сержант") == listed("rank=mladshiy") == [a] and listed("rank=генерал") == []
    assert listed(f"medal={medal['slug']}&view=table") == [a]
    assert json.loads(client.get("/api/v1/people?year=1943").text)["items"][0]["id"] == b

"""Public pages: /{uz|uz-cyrl|uz-new|ru|en}/..."""
import calendar
import gzip
import json
from datetime import date
from typing import Annotated, Literal, NamedTuple
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from starlette.datastructures import FormData

from . import i18n, people, photos
from .db import dumps
from .i18n import Translator
from .security import lay_flower, today
from .web import Id, client_key, get_db, templates, text_field, to_int

router = APIRouter()
STORIES_PER_PAGE = 20
NAMES_ON_THE_WALL = 240  # a different part of a longer list each day
MOST_FLOWERS_DRAWN = 90

# Width and height of static/img/carnation-1.webp and so on.
STEMS = ((330, 808), (385, 808), (312, 808), (411, 562), (424, 808), (341, 808), (435, 808))


class Stem(NamedTuple):
    number: int
    kind: int
    width: int
    height: int
    x: int
    y: int
    angle: int
    scale: float


def laid_stems(count: int) -> list[Stem]:
    """Where each laid flower lies, blooms towards the visitor, in drawing order: blooms further away
    cover the stems of the nearer ones. A flower never moves when others are added: the heap only
    grows outwards from the middle."""
    stems = []
    for i in range(min(count, MOST_FLOWERS_DRAWN)):
        kind = (0, 1, 4, 6, 2, 5, 3)[i % 7]
        side = (i * 0.6180339 + 0.5) % 1 - 0.5
        x = round(800 + side * min(1640, 300 + 44 * i))
        depth = i * 0.7548777 % 1 * max(0, 1 - abs(x - 800) / 900) * min(1, i / 14)
        stems.append(Stem(i + 1, kind + 1, *STEMS[kind], x=x, y=round(408 - 210 * depth + i * 37 % 23),
                          angle=round(180 - side * 34 + i * 29 % 45 - 22), scale=round(0.46 + i * 3 % 7 / 90, 2)))
    return sorted(stems, key=lambda stem: -stem.y)


templates.env.globals.update(laid_stems=laid_stems)

# Equirectangular projection the region outlines in app/data/regions.json were drawn with.
MAP_WIDTH, MAP_HEIGHT = 1000, 664


def map_point(lat: float, lon: float) -> tuple[int, int]:
    return round((lon - 55.9758) * 0.750111 * 74.52543 + 20), round((45.558719 - lat) * 74.52543 + 20)


class Page:
    """Everything a public handler needs: database, language and rendering."""

    def __init__(self, request: Request, lang: str, db=Depends(get_db)):
        if lang not in i18n.SLUGS:
            raise HTTPException(404)
        self.request, self.db = request, db
        self.settings = request.app.state.settings
        self.t = Translator(db, i18n.SLUGS[lang])

    def render(self, template: str, status_code: int = 200, **context):
        path = self.request.url.path.split("/", 2)
        # A rejected message re-renders the person page under the address of the POST.
        rest = path[2].removesuffix("/message") if len(path) > 2 else ""
        response = templates.TemplateResponse(
            self.request, template, {
                "t": self.t, "rest": rest, "query": self.request.url.query,
                "flash": self.request.query_params.get("done"), "section": template.removesuffix(".html"), **context,
            }, status_code=status_code)
        if self.request.cookies.get("lang") != self.t.slug:
            response.set_cookie("lang", self.t.slug, max_age=31536000, samesite="lax", httponly=True,
                                secure=self.settings.cookie_secure)
        return response

    def url(self, path: str) -> str:
        return f"/{self.t.slug}{path}"

    def allow(self, bucket: str, limit: int, seconds: int = 3600) -> bool:
        return self.request.app.state.limiter.allow(bucket, client_key(self.request), limit, seconds)

    def person(self, person_id: int):
        row = people.published(self.db, person_id)
        if not row:
            raise HTTPException(404)
        return row

    def categories(self):
        return self.db.execute("SELECT * FROM categories WHERE active ORDER BY sort, id").fetchall()

    def regions(self):
        return self.db.execute("SELECT * FROM regions ORDER BY sort, id").fetchall()


PageDep = Annotated[Page, Depends()]


async def read_form(request: Request) -> FormData:
    return await request.form(max_files=0, max_fields=40)


FormDep = Annotated[FormData, Depends(read_form)]


@router.get("/")
def root(request: Request):
    slug = i18n.preferred_slug(request.cookies.get("lang"), request.headers.get("accept-language", ""),
                               request.state.language)
    return RedirectResponse(f"/{slug}", 302, {"Vary": "Accept-Language, Cookie", "Cache-Control": "no-cache"})


QUOTES = ("SELECT q.*, p.name AS portrait_name, p.credit, p.license, p.license_url, p.source_url AS portrait_url"
          " FROM quotes q LEFT JOIN portraits p ON p.id = q.portrait_id AND p.active"
          " WHERE q.active AND q.lang = ? ORDER BY q.date DESC, q.id")


def quotes_for(page: Page) -> list:
    """Quotes with their portraits, a different one first each day. Uzbek quotes are shown
    exactly as published, in either script, never converted."""
    rows = page.db.execute(QUOTES, (page.t.lang,)).fetchall()
    if not rows and page.t.lang in i18n.UZBEK:
        rows = page.db.execute(QUOTES, ("uz_latn",)).fetchall()
    first = today().toordinal() % len(rows) if rows else 0
    return rows[first:] + rows[:first]


PEOPLE = ("SELECT p.*, c.name AS category_name, r.name AS region_name{extra} FROM people p"
          " JOIN categories c ON c.id = p.category_id LEFT JOIN regions r ON r.id = p.region_id"
          " WHERE p.verification = 'published'")
STORIES = (" FROM messages m JOIN people p ON p.id = m.person_id"
           " WHERE m.status = 'published' AND p.verification = 'published'")
THANKS = " FROM messages WHERE person_id IS NULL AND status = 'published'"


def nearest_dates(db, limit: int = 4) -> list:
    """Remembrance dates from today onwards, wrapping around the year."""
    return db.execute(
        PEOPLE.format(extra=", substr(p.death, 6) AS day") + " AND length(p.death) = 10"
        " ORDER BY substr(p.death, 6) < ?, substr(p.death, 6), p.death LIMIT ?", (f"{today():%m-%d}", limit)).fetchall()


def common_flowers(db) -> int:
    return db.execute("SELECT coalesce(sum(n), 0) FROM common_flowers").fetchone()[0]


@router.get("/{lang}")
def home(page: PageDep):
    db = page.db
    categories = db.execute(
        "SELECT c.*, (SELECT count(*) FROM people p WHERE p.category_id = c.id AND p.verification = 'published') AS n"
        " FROM categories c WHERE c.active ORDER BY c.sort, c.id").fetchall()
    total = db.execute("SELECT count(*) FROM people WHERE verification = 'published'").fetchone()[0]
    _, shapes, _, points = map_data(db)
    return page.render(
        "home.html", categories=categories, quotes=quotes_for(page), total=total, flowers=common_flowers(db),
        names=db.execute("SELECT id, name, birth, death, status FROM people WHERE verification = 'published'"
                         " ORDER BY id * ? % 7919, id LIMIT ?", (today().toordinal() % 7918 + 1, NAMES_ON_THE_WALL)).fetchall(),
        dates=nearest_dates(db), now=today(),
        thanks=db.execute("SELECT *" + THANKS + " ORDER BY id DESC LIMIT 2").fetchall(),
        stories=db.execute("SELECT m.*, p.name" + STORIES + " ORDER BY m.id DESC LIMIT 2").fetchall(),
        shapes=shapes, points=points, width=MAP_WIDTH, height=MAP_HEIGHT)


@router.get("/{lang}/people")
def people_list(page: PageDep, q: str = "", category: str = "", region: str = "", status: str = "",
                year: str = "", birth: str = "", medal: str = "", rank: str = "", sort: str = "surname",
                view: str = "list", p: str = "1"):
    q, rank = q.strip()[:100], rank.strip()[:100]
    categories, regions = page.categories(), page.regions()
    medals = [m for m in people.counted(page.db, "medals") if m["n"]]
    chosen = {name: next((r for r in rows if r["slug"] == slug), None)
              for name, rows, slug in (("category", categories, category), ("region", regions, region),
                                    ("medal", medals, medal))}
    status = status if status in people.STATUSES else ""
    years = {"year": people.year_range(year), "birth": people.year_range(birth)}
    sort = sort if sort in people.SORTS else "surname"
    number = max(1, to_int(p) or 1)
    rows, total = people.query(
        page.db, page=number, sort=sort, lang=page.t.lang, q=q, status=status, **years,
        ranks=people.matching_ranks(page.db, rank) if rank else None,
        **{name: row and row["id"] for name, row in chosen.items()})
    filters = {"q": q, "status": status, "rank": rank} | {k: row and row["slug"] for k, row in chosen.items()} | {
        k: value and "-".join(dict.fromkeys(value)) for k, value in years.items()}
    filters = {k: v for k, v in filters.items() if v}
    shape = {k: v for k, v, default in (("sort", sort, "surname"), ("view", view, "list"))
             if v != default and v in ("table", *people.SORTS)}
    medals_of = {}
    if shape.get("view") and rows:
        for person_id, name in page.db.execute(
                "SELECT x.person_id, m.name FROM person_medals x JOIN medals m ON m.id = x.medal_id"
                f" WHERE x.person_id IN ({', '.join('?' * len(rows))}) ORDER BY m.sort", [r["id"] for r in rows]):
            medals_of.setdefault(person_id, []).append(name)
    return page.render("people.html", people=rows, total=total, page_number=number,
                       pages=max(1, -(-total // people.PAGE_SIZE)), filters=filters, shape=shape, sort=sort,
                       base_query=urlencode(filters | shape), medals_of=medals_of, medals=medals,
                       address=lambda **change: "?" + urlencode({k: v for k, v in (filters | shape | change).items() if v}),
                       ranks=dict.fromkeys(page.t.content(r).text for r in people.ranks(page.db)),
                       categories=categories, regions=regions, category=chosen["category"])


PHOTOS = (" FROM photos ph JOIN people p ON p.id = ph.person_id JOIN categories c ON c.id = p.category_id"
          " WHERE p.verification = 'published' AND NOT ph.hidden AND (ph.free OR ?)")
PHOTOS_PER_PAGE = 96


def photo_filter(page: Page, category: str) -> tuple[str, list]:
    """FROM and WHERE of the public photographs of a category, or of all."""
    args = [page.settings.show_uncleared_photos]
    return (PHOTOS + " AND c.slug = ?", [*args, category]) if category else (PHOTOS, args)


@router.get("/{lang}/photos")
def photo_wall(page: PageDep, category: str = "", p: str = "1"):
    db, number = page.db, max(1, to_int(p) or 1)
    everything, args = photo_filter(page, "")
    categories = db.execute(f"SELECT c.slug, c.name, count(*) AS n{everything} GROUP BY c.id ORDER BY c.sort, c.id",
                            args).fetchall()
    if category not in [c["slug"] for c in categories]:
        category = ""
    chosen, args = photo_filter(page, category)
    total = db.execute("SELECT count(*)" + chosen, args).fetchone()[0]
    rows = db.execute(f"SELECT p.id, p.name, p.status, p.death, ph.id AS photo_id{chosen} ORDER BY {people.order(lang=page.t.lang)}"
                      " LIMIT ? OFFSET ?", (*args, PHOTOS_PER_PAGE, (number - 1) * PHOTOS_PER_PAGE)).fetchall()
    return page.render("photos.html", people=rows, total=total, everyone=sum(c["n"] for c in categories),
                       categories=categories, category=category, page_number=number,
                       pages=max(1, -(-total // PHOTOS_PER_PAGE)),
                       base_query=urlencode({"category": category} if category else {}))


@router.get("/{lang}/photos.json")
def photo_wall_data(page: PageDep, category: str = ""):
    """Everyone on the wall as [person, photograph, name], for the zoomable grid. A fourth value of 1
    marks a veteran who may be living and is shown without the mourning ribbon."""
    chosen, args = photo_filter(page, category)
    rows = page.db.execute(f"SELECT p.id, ph.id, p.name, p.status = 'veteran' AND COALESCE(p.death, '') = ''{chosen}"
                           f" ORDER BY {people.order(lang=page.t.lang)}", args)
    body, headers = dumps([[pid, photo_id, page.t.name(name), *([1] if living else ())]
                           for pid, photo_id, name, living in rows]).encode(), {}
    if "gzip" in page.request.headers.get("accept-encoding", ""):
        body, headers = gzip.compress(body, 5), {"Content-Encoding": "gzip"}
    return Response(body, media_type="application/json", headers=headers | {"Vary": "Accept-Encoding"})


@router.get("/{lang}/photos/{person_id}")
def photo_card(page: PageDep, person_id: Id):
    """What opens over the wall: who this was."""
    row = page.person(person_id)
    if not photos.is_public(row, page.settings):
        raise HTTPException(404)
    return page.render("photo_card.html", p=row)


@router.get("/photo/{size}/{photo_id}.webp")
def photo_file(request: Request, size: Literal["small", "medium", "large"], photo_id: Id, db=Depends(get_db)):
    settings = request.app.state.settings
    row = db.execute("SELECT ph.file" + PHOTOS + " AND ph.id = ?", (settings.show_uncleared_photos, photo_id)).fetchone()
    if not row:
        raise HTTPException(404)
    # Private: a shared cache would go on serving a photograph that was taken down.
    return FileResponse(settings.photos_dir / f"{row['file']}-{size}.webp",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.get("/{lang}/person/{person_id}")
def person(page: PageDep, person_id: Id):
    return render_person(page, page.person(person_id))


def render_person(page: Page, row, errors=None, values=None):
    db, pid = page.db, row["id"]
    history = [
        {"date": h["created_at"][:10], "action": h["action"], "note": h["note"],
         "fields": ", ".join(page.t("field." + f) for f in json.loads(h["fields"]) if not f.startswith("legal"))}
        for h in db.execute("SELECT * FROM history WHERE person_id = ? AND public ORDER BY id DESC", (pid,))]
    return page.render(
        "person.html", 422 if errors else 200, p=row, has_photo=photos.is_public(row, page.settings), sources=json.loads(row["sources"]),
        medals=people.medals_of(db, pid), memorials=people.memorials_of(db, pid),
        documents=people.documents_of(db, pid),
        others=db.execute(PEOPLE.format(extra="") + " AND p.category_id = ? AND p.id <> ? ORDER BY p.id > ?, p.id DESC LIMIT 12",
                          (row["category_id"], pid, pid)).fetchall(),
        messages=db.execute("SELECT * FROM messages WHERE person_id = ? AND status = 'published'"
                            " ORDER BY id DESC LIMIT 200", (pid,)).fetchall(),
        history=[h for h in history if h["action"] != "updated" or h["fields"]],
        errors=errors or {}, values=values or {})


@router.post("/{lang}/person/{person_id}/flower")
def flower(page: PageDep, person_id: Id):
    page.person(person_id)
    return accept_flower(page, person_id, f"/person/{person_id}")


@router.post("/{lang}/flower")
def flower_for_everyone(page: PageDep):
    return accept_flower(page, None, "")


def accept_flower(page: Page, person_id: int | None, back: str):
    if not page.allow("flower", 60):
        done = "flower_limit"
    else:
        visitor = client_key(page.request) + "\n" + page.request.headers.get("user-agent", "")
        done = "flower" if lay_flower(page.db, person_id, visitor) else "flower_already"
    return RedirectResponse(page.url(f"{back}?done={done}#flowers"), 303)


@router.get("/{lang}/portrait/{portrait_id}")
def portrait(page: PageDep, portrait_id: Id):
    row = page.db.execute("SELECT filename FROM portraits WHERE id = ? AND active", (portrait_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return FileResponse(page.settings.documents_dir / row["filename"],
                        headers={"Cache-Control": "public, max-age=3600"})


@router.get("/{lang}/document/{document_id}")
def document(page: PageDep, document_id: Id):
    row = page.db.execute("SELECT d.* FROM documents d JOIN people p ON p.id = d.person_id WHERE d.id = ?"
                          " AND d.published AND p.verification = 'published'", (document_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return document_response(page.request, row)


def document_response(request: Request, row):
    return FileResponse(request.app.state.settings.documents_dir / row["filename"], media_type=row["mime"],
                        filename=row["filename"], content_disposition_type="inline")


def check_lengths(t: Translator, values: dict, limits: dict, required: tuple) -> dict:
    errors = {f: t("error.required") for f in required if not values[f]}
    errors |= {f: t("error.long", n=n) for f, n in limits.items() if len(values[f]) > n}
    return errors


@router.post("/{lang}/person/{person_id}/message")
def message(page: PageDep, person_id: Id, form: FormDep):
    row = page.person(person_id)
    return accept_message(page, form, person_id, lambda errors, values: render_person(page, row, errors, values),
                          f"/person/{person_id}?done=message#messages")


def accept_message(page: Page, form: FormData, person_id: int | None, show_errors, success: str):
    values = {f: text_field(form, f) for f in ("author", "relation", "text")}
    errors = check_lengths(page.t, values, {"author": 100, "relation": 100, "text": 3000}, ("author", "text"))
    if not form.get("consent"):
        errors["consent"] = page.t("error.consent")
    trapped = bool(form.get("website"))
    if not errors and not trapped and not page.allow("message", 5):
        errors["form"] = page.t("error.limit")
    if errors:
        return show_errors(errors, values)
    if not trapped:
        with page.db as db:
            db.execute("INSERT INTO messages (person_id, author, relation, text, lang, consent_text)"
                       " VALUES (?,?,?,?,?,?)",
                       (person_id, *values.values(), page.t.lang, page.t("messages.consent")))
    return RedirectResponse(page.url(success), 303)


@router.get("/{lang}/thanks")
def thanks(page: PageDep, p: str = "1"):
    return render_thanks(page, number=max(1, to_int(p) or 1))


def render_thanks(page: Page, errors=None, values=None, number: int = 1):
    total = page.db.execute("SELECT count(*)" + THANKS).fetchone()[0]
    rows = page.db.execute("SELECT *" + THANKS + " ORDER BY id DESC LIMIT ? OFFSET ?",
                           (STORIES_PER_PAGE, (number - 1) * STORIES_PER_PAGE)).fetchall()
    return page.render("thanks.html", 422 if errors else 200, messages=rows, page_number=number,
                       pages=max(1, -(-total // STORIES_PER_PAGE)), errors=errors or {}, values=values or {})


@router.post("/{lang}/thanks")
def thanks_send(page: PageDep, form: FormDep):
    return accept_message(page, form, None, lambda errors, values: render_thanks(page, errors, values),
                          "/thanks?done=message#messages")


SUGGEST_LIMITS = {"name": 200, "birth": 10, "death": 10, "rank": 300, "cause": 1000, "story": 6000, "sources": 2000,
                  "submitter": 100, "contact": 200, "relation": 200}


@router.get("/{lang}/suggest")
def suggest_form(page: PageDep):
    return render_suggest(page)


def render_suggest(page: Page, errors=None, values=None):
    return page.render("suggest.html", 422 if errors else 200, categories=page.categories(), regions=page.regions(),
                       options=lambda rows: [(r["id"], page.t.content(r["name"]).text) for r in rows],
                       errors=errors or {}, values=values or {})


@router.post("/{lang}/suggest")
def suggest(page: PageDep, form: FormDep):
    t = page.t
    values = {f: text_field(form, f) for f in (*SUGGEST_LIMITS, "category", "region", "status")}
    errors = check_lengths(t, values, SUGGEST_LIMITS, ("name", "sources", "submitter", "contact", "relation"))
    dates = {}
    for f in ("birth", "death"):
        try:
            dates[f] = people.parse_date(values[f])
        except ValueError:
            errors[f] = t("error.date")
    if len(dates) == 2 and not people.dates_in_order(dates["birth"], dates["death"]):
        errors["death"] = t("error.order")
    category = to_int(values["category"])
    if category not in [c["id"] for c in page.categories()]:
        errors["category"] = t("error.choice")
    region = to_int(values["region"])
    if values["region"] and region not in [r["id"] for r in page.regions()]:
        errors["region"] = t("error.choice")
    if values["status"] not in people.STATUSES:
        errors["status"] = t("error.choice")
    payload = {f: values[f] for f in ("name", "status", "rank", "cause", "story", "sources")} | dates | {
        "category_id": category, "region_id": region}
    return accept_suggestion(page, form, "person", None, payload, values, errors, t("form.consent"),
                             lambda: render_suggest(page, errors, values), "/suggest?done=suggest")


@router.get("/{lang}/person/{person_id}/correct")
def correct_form(page: PageDep, person_id: Id):
    return render_correct(page, page.person(person_id))


def render_correct(page: Page, row, errors=None, values=None):
    return page.render("correct.html", 422 if errors else 200, p=row, errors=errors or {}, values=values or {})


@router.post("/{lang}/person/{person_id}/correct")
def correct(page: PageDep, person_id: Id, form: FormDep):
    row, t = page.person(person_id), page.t
    limits = {"text": 6000, "sources": 2000, "submitter": 100, "contact": 200, "relation": 200}
    values = {f: text_field(form, f) for f in (*limits, "kind")}
    errors = check_lengths(t, values, limits, ("text", "submitter", "contact", "relation"))
    if values["kind"] not in ("correction", "removal"):
        errors["kind"] = t("error.choice")
    payload = {"text": values["text"], "sources": values["sources"]}
    return accept_suggestion(page, form, values["kind"], person_id, payload, values, errors, t("correct.consent"),
                             lambda: render_correct(page, row, errors, values),
                             f"/person/{person_id}/correct?done=suggest")


def accept_suggestion(page, form, kind, person_id, payload, values, errors, consent_text, show_errors, success):
    if not form.get("consent"):
        errors["consent"] = page.t("error.consent")
    trapped = bool(form.get("website"))
    if not errors and not trapped and not page.allow("suggest", 5):
        errors["form"] = page.t("error.limit")
    if errors:
        return show_errors()
    if not trapped:
        with page.db as db:
            db.execute(
                "INSERT INTO suggestions (kind, person_id, payload, lang, submitter, contact, relation, consent_text)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (kind, person_id, dumps(payload), page.t.lang, values["submitter"], values["contact"],
                 values["relation"], consent_text))
    return RedirectResponse(page.url(success), 303)


@router.get("/{lang}/calendar")
def on_this_day(page: PageDep, month: str = "", day: str = ""):
    now = today()
    m, d = to_int(month) or now.month, to_int(day) or (now.day if not month else 1)
    # A leap year, so that 29 February exists.
    if not 1 <= m <= 12 or not 1 <= d <= calendar.monthrange(2024, m)[1]:
        raise HTTPException(404)
    key = f"{m:02}-{d:02}"
    rows = page.db.execute(
        PEOPLE.format(extra=", substr(p.death, 6) = :key AS died") + " AND (substr(p.death, 6) = :key OR substr(p.birth, 6) = :key)"
        " ORDER BY died DESC, p.death", {"key": key}).fetchall()
    marked = {int(r[0]) for r in page.db.execute(
        "SELECT substr(death, 9) FROM people WHERE verification = 'published' AND length(death) = 10"
        " AND substr(death, 6, 2) = :m UNION SELECT substr(birth, 9) FROM people WHERE verification = 'published'"
        " AND length(birth) = 10 AND substr(birth, 6, 2) = :m", {"m": f"{m:02}"})}
    # The grid uses the current year's weekdays.
    first = date(now.year, m, 1).weekday()
    return page.render("calendar.html", people=rows, month=m, day=d, first=first, marked=marked, now=now,
                       days=29 if m == 2 else calendar.monthrange(now.year, m)[1])


def map_data(db):
    """Regions with counts, their shaded outlines, memorial places and their points."""
    regions = db.execute(
        "SELECT r.*, (SELECT count(*) FROM people p WHERE p.region_id = r.id AND p.verification = 'published') AS n"
        " FROM regions r ORDER BY r.sort, r.id").fetchall()
    memorials = db.execute(
        "SELECT m.*, r.name AS region_name FROM memorials m LEFT JOIN regions r ON r.id = m.region_id"
        " WHERE m.active ORDER BY r.sort, m.id").fetchall()
    most = max((r["n"] for r in regions), default=0) or 1
    shapes = [(r, 0 if not r["n"] else max(1, round(4 * r["n"] / most))) for r in regions if r["map_path"]]
    points = [(m["id"], *map_point(m["lat"], m["lon"])) for m in memorials
              if m["lat"] is not None and m["lon"] is not None]
    return regions, shapes, memorials, [p for p in points if 0 <= p[1] <= MAP_WIDTH and 0 <= p[2] <= MAP_HEIGHT]


@router.get("/{lang}/map")
def memory_map(page: PageDep):
    regions, shapes, memorials, points = map_data(page.db)
    return page.render("map.html", regions=regions, shapes=shapes, memorials=memorials, points=points,
                       width=MAP_WIDTH, height=MAP_HEIGHT)


@router.get("/{lang}/stories")
def stories(page: PageDep, p: str = "1"):
    number = max(1, to_int(p) or 1)
    total = page.db.execute("SELECT count(*)" + STORIES).fetchone()[0]
    rows = page.db.execute("SELECT m.*, p.name" + STORIES + " ORDER BY m.id DESC LIMIT ? OFFSET ?",
                           (STORIES_PER_PAGE, (number - 1) * STORIES_PER_PAGE)).fetchall()
    return page.render("stories.html", messages=rows, page_number=number, pages=max(1, -(-total // STORIES_PER_PAGE)),
                       base_query="")


@router.get("/{lang}/stats")
def stats(page: PageDep):
    return page.render("stats.html", **people.statistics(page.db))


@router.get("/{lang}/about")
def about(page: PageDep):
    return page.render("text.html", key="about")


@router.get("/{lang}/privacy")
def privacy(page: PageDep):
    return page.render("text.html", key="privacy")

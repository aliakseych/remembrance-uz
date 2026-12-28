"""Admin panel (in Russian): /admin"""
import hmac
import json
import re
import secrets
import sqlite3
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from starlette.datastructures import FormData, UploadFile

from . import csv_import, i18n, people, photos
from .db import atomic, dumps
from .public import document_response
from .security import SESSION_COOKIE, SESSION_SECONDS
from .translit import LANGS
from .web import Id, client_key, file_response, get_db, templates, text_field, to_int

router = APIRouter(prefix="/admin")

MAX_FILE = 10 * 1024 * 1024
FILE_TYPES = ((b"\xff\xd8\xff", "image/jpeg", ".jpg"), (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
              (b"%PDF-", "application/pdf", ".pdf"))
LEGAL_BASIS_LABELS = {"": "Не указано", "heirs_consent": "Согласие наследников",
                      "own_consent": "Согласие самого человека", "official_publication": "Официальная публикация"}
VERIFICATION_LABELS = {"draft": "Черновик", "verified": "Проверено", "published": "Опубликовано"}
ACTION_LABELS = {"created": "Создано", "imported": "Импортировано", "suggested": "Создано из заявки",
                 "updated": "Изменено", "draft": "Возвращено в черновики", "verified": "Проверено",
                 "published": "Опубликовано", "unpublished": "Снято с публикации", "document": "Документ опубликован",
                 "photo": "Фотография добавлена", "photo_shown": "Фотография показана",
                 "photo_hidden": "Фотография скрыта", "photo_deleted": "Фотография удалена"}
FIELD_LABELS = {"name": "Имя", "rank": "Звание или должность", "unit": "Место службы или работы",
                "cause": "Обстоятельства гибели", "bio": "Биография", "birth": "Дата рождения",
                "death": "Дата смерти", "status": "Статус", "category_id": "Категория", "region_id": "Регион",
                "sources": "Источники", "legal_basis": "Правовое основание", "legal_note": "Пояснение к основанию",
                "medals": "Награды", "memorials": "Места памяти"}
templates.env.globals.update(
    LANGS=LANGS, VERIFICATION_LABELS=VERIFICATION_LABELS, ACTION_LABELS=ACTION_LABELS, FIELD_LABELS=FIELD_LABELS,
    LEGAL_BASIS_LABELS=LEGAL_BASIS_LABELS)


class Admin:
    """A signed-in administrator's request."""

    def __init__(self, request: Request, db=Depends(get_db)):
        self.request, self.db = request, db
        self.csrf = request.app.state.auth.csrf_token(db, request.cookies.get(SESSION_COOKIE))
        if not self.csrf:
            raise HTTPException(303, headers={"Location": "/admin/login"})

    def render(self, template: str, status_code: int = 200, **context):
        waiting = self.db.execute("SELECT (SELECT count(*) FROM suggestions WHERE status = 'new'),"
                                  " (SELECT count(*) FROM messages WHERE status = 'new')").fetchone()
        return templates.TemplateResponse(
            self.request, f"admin/{template}",
            {"csrf": self.csrf, "waiting": waiting, "entities": ENTITIES,
             "done": DONE.get(self.request.query_params.get("done", "")), **context}, status_code=status_code)

    def one(self, sql: str, *args) -> sqlite3.Row:
        row = self.db.execute(sql, args).fetchone()
        if not row:
            raise HTTPException(404, "Запись не найдена")
        return row


AdminDep = Annotated[Admin, Depends()]
DONE = {"saved": "Сохранено.", "deleted": "Удалено.", "created": "Создан черновик. Проверьте сведения и источники.",
        "state": "Состояние изменено.", "erased": "Значения и пояснение стёрты.", "bulk": "Готово.", "import": "Импорт завершён, записи добавлены как черновики."}


async def admin_form(request: Request, admin: AdminDep) -> FormData:
    """Form of a signed-in administrator; parsed only after the session check."""
    form = await request.form(max_files=1, max_fields=1000)
    token = form.get("csrf", "")
    if not isinstance(token, str) or not hmac.compare_digest(token.encode(), admin.csrf.encode()):
        raise HTTPException(403, "Форма устарела. Откройте страницу заново.")
    return form


AdminForm = Annotated[FormData, Depends(admin_form)]

# Facts in free text, scans and messages cannot be detected by the program, so whoever makes them public confirms.
CONFIRMATION = ("Проверено: здесь нет сведений о здоровье, репрессиях, судимости и других особых данных,"
                " либо на их публикацию есть согласие или они опубликованы официально.")
NOT_CONFIRMED = "Подтвердите, что особые персональные данные проверены."
templates.env.globals.update(CONFIRMATION=CONFIRMATION)


def go(path: str) -> RedirectResponse:
    return RedirectResponse(f"/admin{path}", 303)


# Sign in

def login_page(request: Request, error: str = "", status_code: int = 200):
    enabled = request.app.state.settings.admin_enabled
    return templates.TemplateResponse(request, "admin/login.html", {"enabled": enabled, "error": error},
                                      status_code=status_code if enabled else 503)


@router.get("/login")
def login_form(request: Request):
    return login_page(request)


async def login_fields(request: Request) -> FormData:
    return await request.form(max_files=0, max_fields=5)


@router.post("/login")
def login(request: Request, form: Annotated[FormData, Depends(login_fields)], db=Depends(get_db)):
    state = request.app.state
    if not state.settings.admin_enabled:
        return login_page(request)
    if not state.limiter.allow("login", client_key(request), 10, 900):
        return login_page(request, "Слишком много попыток. Попробуйте через 15 минут.", 429)
    if not state.auth.check(text_field(form, "username"), str(form.get("password", ""))):
        return login_page(request, "Неверное имя или пароль.", 401)
    response = go("")
    response.set_cookie(SESSION_COOKIE, state.auth.new_session(db), max_age=SESSION_SECONDS, path="/admin",
                        httponly=True, samesite="strict", secure=state.settings.cookie_secure)
    return response


@router.post("/logout")
def logout(admin: AdminDep, form: AdminForm):
    admin.request.app.state.auth.end_session(admin.db, admin.csrf)
    response = go("/login")
    response.delete_cookie(SESSION_COOKIE, path="/admin")
    return response


@router.get("")
def dashboard(admin: AdminDep):
    counts = dict(admin.db.execute("SELECT verification, count(*) FROM people GROUP BY verification").fetchall())
    contact_set = admin.db.execute("SELECT count(DISTINCT key) FROM texts WHERE value <> ''"
                                   " AND key IN ('operator.name', 'operator.contact')").fetchone()[0] == 2
    return admin.render("dashboard.html", counts=counts, contact_set=contact_set)


# People

def localized_field(form: FormData, name: str) -> dict:
    values = {lang: text_field(form, f"{name}.{lang}") for lang in LANGS}
    return {lang: value for lang, value in values.items() if value}


ADMIN_PAGE_SIZE = 100
LEGAL_FILTER = {"missing": "Не указано", "set": "Указано"}
BULK_ACTIONS = {"legal": "Указать правовое основание", "verified": "Отметить проверенными", "published": "Опубликовать",
                "draft": "Снять с публикации, вернуть в черновики", "delete": "Удалить"}


def people_filters(values) -> dict:
    """Filters of the people list from a query string or a form, only known values."""
    def one_of(name, allowed):
        return values.get(name) if values.get(name) in allowed else ""

    return {"q": str(values.get("q") or "").strip()[:100], "verification": one_of("verification", people.VERIFICATION),
            "category": to_int(values.get("category")), "region": to_int(values.get("region")),
            "legal": one_of("legal", LEGAL_FILTER)}


@router.get("/people")
def people_list(admin: AdminDep, p: str = "1"):
    filters, number = people_filters(admin.request.query_params), max(1, to_int(p) or 1)
    rows, total = people.query(admin.db, page=number, size=ADMIN_PAGE_SIZE, lang="ru", **filters)
    return admin.render("people.html", people=rows, total=total, page_number=number, filters=filters,
                        pages=max(1, -(-total // ADMIN_PAGE_SIZE)), actions=BULK_ACTIONS, legal_filter=LEGAL_FILTER,
                        base_query=urlencode({k: v for k, v in filters.items() if v}),
                        categories=admin.db.execute("SELECT * FROM categories ORDER BY sort, id").fetchall(),
                        regions=admin.db.execute("SELECT * FROM regions ORDER BY sort, id").fetchall())


def bulk_action(form: FormData) -> str:
    action = text_field(form, "action")
    if action not in BULK_ACTIONS:
        raise HTTPException(400, "Выберите действие")
    return action


@router.post("/people/bulk/review")
def people_bulk_review(admin: AdminDep, form: AdminForm):
    """Shows what is about to happen; the reviewed ids, not the filter, go on to people_bulk()."""
    action, filters = bulk_action(form), people_filters(form)
    if form.get("scope") == "all":
        condition, args = people.conditions(**filters)
    else:
        ids = [i for i in map(to_int, form.getlist("id")) if i]
        condition, args = f"p.id IN ({', '.join('?' * len(ids))})", ids
    rows = admin.db.execute(f"SELECT id, name, birth, death, verification, legal_basis FROM people p WHERE {condition}"
                            f" ORDER BY {people.order(lang='ru')}", args).fetchall()
    if not rows:
        raise HTTPException(400, "Не выбрано ни одной записи")
    return render_review(admin, action, rows, urlencode({k: v for k, v in filters.items() if v}))


def render_review(admin: Admin, action: str, rows: list, back: str, errors=None, basis="", note=""):
    return admin.render("bulk_review.html", 422 if errors else 200, action=action, label=BULK_ACTIONS[action], rows=rows,
                        back=back, errors=errors or [], basis=basis, note=note,
                        bases=[(k, v) for k, v in LEGAL_BASIS_LABELS.items() if k])


@router.post("/people/bulk")
def people_bulk(admin: AdminDep, form: AdminForm):
    action = bulk_action(form)
    if action == "published" and not form.get("confirmed"):
        raise HTTPException(400, NOT_CONFIRMED)
    # The review page sends one comma-separated field: a form has a limit on the number of fields.
    ids = {i for value in form.getlist("id") for i in map(to_int, str(value).split(",")) if i}
    rows = [r for r in admin.db.execute("SELECT id, name, birth, death, verification, legal_basis FROM people p"
                                        f" ORDER BY {people.order(lang='ru')}") if r["id"] in ids]
    back = urlencode({k: v for k, v in people_filters(dict(parse_qsl(text_field(form, "back")))).items() if v})
    basis, note = text_field(form, "legal_basis"), text_field(form, "legal_note")
    if action == "legal" and (basis not in people.LEGAL_BASES or not basis or not note):
        return render_review(admin, action, rows, back, ["Выберите основание и напишите пояснение."], basis, note)
    if action == "delete" and text_field(form, "count") != str(len(rows)):
        return render_review(admin, action, rows, back, [f"Чтобы удалить записи, введите их число: {len(rows)}."])
    failed, files = [], []
    db = admin.db

    def change():
        nonlocal files
        for row in rows:
            problems = []
            if action == "delete":
                files += people.delete(db, row["id"], bool(form.get("suggestions")))
            elif action == "legal":
                if not people.set_legal(db, row["id"], basis, note, bool(form.get("replace"))):
                    problems = [f"Основание уже указано: {LEGAL_BASIS_LABELS[row['legal_basis']].lower()}."]
            else:
                problems = people.set_verification(db, row["id"], action)
            if problems:
                failed.append((row["id"], people.display_name(row["name"]), problems))

    atomic(db, change)
    photos.remove(admin.request.app.state.settings.data_dir, files)
    if failed:
        return admin.render("bulk_failed.html", 422, failed=failed, changed=len(rows) - len(failed), back=back)
    return go(f"/people?{back}&done=bulk" if back else "/people?done=bulk")


def person_form(admin: Admin, person, *, errors=None, status_code=200, medals=None, memorials=None, note=""):
    """`person` is a row or an equal dict of submitted values; its id is None for a new record."""
    db, pid = admin.db, person["id"]
    return admin.render(
        "person.html", status_code, p=person, errors=errors or [], note=note,
        medals=people.medal_ids(db, pid) if medals is None and pid else medals or [],
        memorials=people.memorial_ids(db, pid) if memorials is None and pid else memorials or [],
        all_medals=db.execute("SELECT * FROM medals ORDER BY sort, id").fetchall(),
        all_memorials=db.execute("SELECT * FROM memorials ORDER BY id").fetchall(),
        categories=db.execute("SELECT * FROM categories ORDER BY sort, id").fetchall(),
        regions=db.execute("SELECT * FROM regions ORDER BY sort, id").fetchall(),
        problems=people.publish_problems(db, pid) if pid else [],
        photo=db.execute("SELECT * FROM photos WHERE person_id = ?", (pid,)).fetchone(),
        show_uncleared=admin.request.app.state.settings.show_uncleared_photos,
        documents=db.execute("SELECT * FROM documents WHERE person_id = ? ORDER BY id", (pid,)).fetchall(),
        history=db.execute("SELECT * FROM history WHERE person_id = ? ORDER BY id DESC", (pid,)).fetchall())


BLANK = {"id": None, "name": "{}", "rank": "{}", "unit": "{}", "cause": "{}", "bio": "{}", "birth": None,
         "death": None, "status": "fallen", "category_id": None, "region_id": None, "sources_text": "",
         "legal_basis": "", "legal_note": "", "verification": "draft"}


@router.get("/people/new")
def person_new(admin: AdminDep):
    return person_form(admin, BLANK)


def load_person(admin: Admin, person_id: int) -> dict:
    row = dict(admin.one("SELECT * FROM people WHERE id = ?", person_id))
    return row | {"sources_text": people.format_sources(row["sources"])}


@router.get("/people/{person_id}")
def person_edit(admin: AdminDep, person_id: Id):
    return person_form(admin, load_person(admin, person_id))


@router.post("/people/new")
def person_create(admin: AdminDep, form: AdminForm):
    return save_person(admin, form, None)


@router.post("/people/{person_id}")
def person_update(admin: AdminDep, form: AdminForm, person_id: Id):
    return save_person(admin, form, load_person(admin, person_id))


def save_person(admin: Admin, form: FormData, old: dict | None):
    db, errors = admin.db, []
    data = {f: localized_field(form, f) for f in people.LOCALIZED}
    if not data["name"]:
        errors.append("Укажите имя хотя бы на одном языке.")
    for f, label in (("birth", "Дата рождения"), ("death", "Дата смерти")):
        try:
            data[f] = people.parse_date(text_field(form, f))
        except ValueError:
            data[f] = None
            errors.append(f"{label}: введите 1943, 05.1943 или 09.05.1943.")
    if not people.dates_in_order(data["birth"], data["death"]):
        errors.append("Дата смерти раньше даты рождения.")
    data["status"] = text_field(form, "status")
    data["legal_basis"], data["legal_note"] = text_field(form, "legal_basis"), text_field(form, "legal_note")
    if data["status"] not in people.STATUSES or data["legal_basis"] not in people.LEGAL_BASES:
        errors.append("Выберите статус и основание из списка.")
    data["category_id"], data["region_id"] = to_int(text_field(form, "category_id")), to_int(text_field(form, "region_id"))
    if not data["category_id"]:
        errors.append("Выберите категорию.")
    sources_text = text_field(form, "sources")
    try:
        data["sources"] = people.parse_sources(sources_text)
    except ValueError as e:
        data["sources"] = []
        errors.append(f"Источники: неверный адрес «{e}».")
    medals, memorials = ([i for i in map(to_int, form.getlist(k)) if i] for k in ("medals", "memorials"))
    note = text_field(form, "note")
    if old and old["verification"] == "published" and not form.get("confirmed"):
        errors.append(NOT_CONFIRMED)

    if not errors:
        try:
            def write():
                pid = people.save(db, data, old and old["id"], medals, memorials, note)
                if old and old["verification"] != "draft" and (problems := people.publish_problems(db, pid)):
                    raise PublishBlocked(problems)
                return pid

            return go(f"/people/{atomic(db, write)}?done=saved")
        except PublishBlocked as e:
            errors = [*e.args[0], "Запись уже проверена или опубликована, поэтому без этого её нельзя сохранить."]
        except sqlite3.IntegrityError:
            errors.append("Выбранного значения больше нет в справочнике. Обновите страницу.")
    shown = data | {f: dumps(data[f]) for f in people.LOCALIZED} | {
        "id": old and old["id"], "verification": old["verification"] if old else "draft", "sources_text": sources_text,
        "birth": text_field(form, "birth"), "death": text_field(form, "death")}
    return person_form(admin, shown, errors=errors, status_code=422, medals=medals, memorials=memorials, note=note)


class PublishBlocked(Exception):
    pass


@router.post("/people/{person_id}/state")
def person_state(admin: AdminDep, form: AdminForm, person_id: Id):
    person, state = load_person(admin, person_id), text_field(form, "state")
    if state not in people.VERIFICATION:
        raise HTTPException(400, "Неизвестное состояние")
    if state == "published" and not form.get("confirmed"):
        return person_form(admin, person, errors=[NOT_CONFIRMED], status_code=422)
    with admin.db as db:
        problems = people.set_verification(db, person_id, state)
    if problems:
        return person_form(admin, person, errors=problems, status_code=422)
    return go(f"/people/{person_id}?done=state")


@router.post("/people/{person_id}/delete")
def person_delete(admin: AdminDep, form: AdminForm, person_id: Id):
    with admin.db as db:
        files = people.delete(db, person_id, bool(form.get("suggestions")))
    photos.remove(admin.request.app.state.settings.data_dir, files)
    return go("/people?done=deleted")


@router.post("/history/{entry_id}/erase")
def history_erase(admin: AdminDep, form: AdminForm, entry_id: Id):
    """Erase old and new values and the note; which fields changed stays known."""
    row = admin.one("SELECT * FROM history WHERE id = ?", entry_id)
    with admin.db as db:
        db.execute("UPDATE history SET fields = ?, note = '' WHERE id = ?",
                   (dumps(dict.fromkeys(json.loads(row["fields"]))), entry_id))
    return go(f"/people/{row['person_id']}?done=erased#history")


# Documents

def sniff(content: bytes) -> tuple[str, str] | None:
    for magic, mime, suffix in FILE_TYPES:
        if content.startswith(magic):
            return mime, suffix
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


@router.post("/people/{person_id}/documents")
def document_add(admin: AdminDep, form: AdminForm, person_id: Id):
    person = load_person(admin, person_id)
    title, rights, upload = localized_field(form, "title"), text_field(form, "rights_note"), form.get("file")
    content = upload.file.read(MAX_FILE + 1) if isinstance(upload, UploadFile) else b""
    kind = sniff(content)
    errors = []
    if not title:
        errors.append("Документ: укажите название.")
    if not rights:
        errors.append("Документ: укажите, на каком праве публикуется скан.")
    if len(content) > MAX_FILE:
        errors.append("Документ: файл больше 10 МБ.")
    elif not kind:
        errors.append("Документ: нужен файл JPEG, PNG, WebP или PDF.")
    if errors:
        return person_form(admin, person, errors=errors, status_code=422)
    mime, suffix = kind
    filename = secrets.token_hex(16) + suffix
    path = admin.request.app.state.settings.documents_dir / filename
    path.write_bytes(content)
    try:
        with admin.db as db:
            db.execute("INSERT INTO documents (person_id, title, filename, mime, rights_note) VALUES (?,?,?,?,?)",
                       (person_id, dumps(title), filename, mime, rights))
    except sqlite3.Error:
        path.unlink()
        raise
    return go(f"/people/{person_id}?done=saved#documents")


@router.get("/documents/{document_id}")
def document_view(admin: AdminDep, document_id: Id):
    return document_response(admin.request, admin.one("SELECT * FROM documents WHERE id = ?", document_id))


@router.post("/documents/{document_id}")
def document_change(admin: AdminDep, form: AdminForm, document_id: Id):
    row, action = admin.one("SELECT * FROM documents WHERE id = ?", document_id), text_field(form, "action")
    if action == "publish" and not form.get("confirmed"):
        return person_form(admin, load_person(admin, row["person_id"]), errors=[NOT_CONFIRMED], status_code=422)
    with admin.db as db:
        if action == "delete":
            db.execute("DELETE FROM documents WHERE id = ?", (document_id,))
        elif action in ("publish", "hide"):
            db.execute("UPDATE documents SET published = ? WHERE id = ?", (action == "publish", document_id))
            if action == "publish" and not row["published"]:
                people.record(db, row["person_id"], "document", public=True)
        else:
            raise HTTPException(400, "Неизвестное действие")
    if action == "delete":
        (admin.request.app.state.settings.documents_dir / row["filename"]).unlink(missing_ok=True)
    return go(f"/people/{row['person_id']}?done=saved#documents")


# Photograph of a person

@router.get("/photos/{photo_id}")
def photo_view(admin: AdminDep, photo_id: Id):
    """Also of drafts and hidden ones, unlike the public address."""
    row = admin.one("SELECT file FROM photos WHERE id = ?", photo_id)
    return file_response(admin.request.app.state.settings.photos_dir / f"{row['file']}-large.webp")


@router.post("/people/{person_id}/photo")
def photo_change(admin: AdminDep, form: AdminForm, person_id: Id):
    person, action = load_person(admin, person_id), text_field(form, "action")
    settings, db = admin.request.app.state.settings, admin.db
    makes_public = action in ("upload", "show") and person["verification"] == "published"
    errors = [NOT_CONFIRMED] if makes_public and not form.get("confirmed") else []
    if action == "upload" and not errors:
        values = {f: text_field(form, f) for f in ("source_url", "license", "credit")}
        try:
            content, _ = read_image(form, "file")
            if not content:
                raise ValueError("выберите файл")
            if not values["credit"] or len(values["credit"]) > photos.CREDIT_LIMIT:
                raise ValueError(f"укажите автора или владельца снимка, не больше {photos.CREDIT_LIMIT} знаков")
            if not re.fullmatch(r"https?://[^\s/]+\S*|", values["source_url"]):
                raise ValueError("адрес источника должен начинаться с https://")
            values["license"] = values["license"] or "unclear"
            photos.store(db, settings.data_dir, person_id, content, **values)
            with db:
                people.record(db, person_id, "photo", note=values["source_url"])
        except ValueError as e:
            errors.append(f"Фотография: {e}.")
    if errors:
        return person_form(admin, person, errors=errors, status_code=422)
    if action != "upload":
        row = admin.one("SELECT * FROM photos WHERE person_id = ?", person_id)
        with db:
            if action == "delete":
                db.execute("DELETE FROM photos WHERE id = ?", (row["id"],))
            elif action in ("show", "hide"):
                db.execute("UPDATE photos SET hidden = ? WHERE id = ?", (action == "hide", row["id"]))
            else:
                raise HTTPException(400, "Неизвестное действие")
            people.record(db, person_id, {"delete": "photo_deleted", "show": "photo_shown", "hide": "photo_hidden"}[action])
        if action == "delete":
            photos.remove(settings.data_dir, photos.files(row["file"]))
    return go(f"/people/{person_id}?done=saved#photo")


# Review queue

@router.get("/suggestions")
def suggestions(admin: AdminDep, status: str = "new"):
    rows = admin.db.execute(
        "SELECT s.*, p.name AS person_name, c.name AS category_name, r.name AS region_name FROM suggestions s"
        " LEFT JOIN people p ON p.id = s.person_id"
        " LEFT JOIN categories c ON c.id = json_extract(s.payload, '$.category_id')"
        " LEFT JOIN regions r ON r.id = json_extract(s.payload, '$.region_id')"
        " WHERE s.status = ? ORDER BY s.kind = 'removal' DESC, s.id LIMIT 200", (status,)).fetchall()
    return admin.render("suggestions.html", rows=rows, status=status)


@router.post("/suggestions/{suggestion_id}")
def suggestion_decide(admin: AdminDep, form: AdminForm, suggestion_id: Id):
    row, action = admin.one("SELECT * FROM suggestions WHERE id = ?", suggestion_id), text_field(form, "action")
    db = admin.db

    def decide():
        if action == "delete":
            db.execute("DELETE FROM suggestions WHERE id = ?", (suggestion_id,))
            return go("/suggestions?done=deleted")
        if action not in ("approve", "reject"):
            raise HTTPException(400, "Неизвестное действие")
        # The status condition makes a double click harmless.
        changed = db.execute(
            "UPDATE suggestions SET status = ?, decided_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'new'",
            ("approved" if action == "approve" else "rejected", suggestion_id)).rowcount
        if changed and action == "approve" and row["kind"] == "person":
            try:
                pid = people.save(db, people.from_suggestion(row), action="suggested")
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Категория или регион из заявки удалены из справочника") from None
            db.execute("UPDATE suggestions SET person_id = ? WHERE id = ?", (pid, suggestion_id))
            return go(f"/people/{pid}?done=created")

    if response := atomic(db, decide):
        return response
    return go("/suggestions?done=saved")


@router.get("/messages")
def messages(admin: AdminDep, status: str = "new"):
    rows = admin.db.execute("SELECT m.*, p.name AS person_name FROM messages m LEFT JOIN people p ON p.id = m.person_id"
                            " WHERE m.status = ? ORDER BY m.id DESC LIMIT 200", (status,)).fetchall()
    return admin.render("messages.html", rows=rows, status=status)


@router.post("/messages/{message_id}")
def message_decide(admin: AdminDep, form: AdminForm, message_id: Id):
    row, action = admin.one("SELECT * FROM messages WHERE id = ?", message_id), text_field(form, "action")
    if action == "published" and not form.get("confirmed"):
        raise HTTPException(400, NOT_CONFIRMED)
    with admin.db as db:
        if action == "delete":
            db.execute("DELETE FROM messages WHERE id = ?", (message_id,))
        elif action in ("published", "hidden"):
            db.execute("UPDATE messages SET status = ? WHERE id = ?", (action, message_id))
        else:
            raise HTTPException(400, "Неизвестное действие")
    return go(f"/messages?status={row['status']}&done=saved")


# CSV import

@router.get("/import")
def import_page(admin: AdminDep):
    slugs = {t: [r[0] for r in admin.db.execute(f"SELECT slug FROM {t} ORDER BY sort, id")]
             for t in ("categories", "regions", "medals")}
    return admin.render("import.html", slugs=slugs)


@router.get("/import/template.csv")
def import_template(admin: AdminDep):
    return Response(csv_import.template(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="people-template.csv"'})


@router.post("/import")
def import_preview(admin: AdminDep, form: AdminForm):
    """Dry run: nothing is added to people until the preview is confirmed."""
    upload = form.get("file")
    try:
        if not isinstance(upload, UploadFile) or not upload.filename:
            raise csv_import.CsvError("Выберите файл CSV.")
        text = csv_import.decode(upload.file.read())
        rows = csv_import.parse(admin.db, text)
    except csv_import.CsvError as e:
        return admin.render("import_preview.html", 422, error=str(e), rows=[], valid=0)
    batch = secrets.token_urlsafe(16)
    with admin.db as db:
        db.execute("INSERT INTO imports (id, content) VALUES (?, ?)", (batch, text))
    return admin.render("import_preview.html", rows=rows, batch=batch, error="",
                        valid=sum(not r.errors for r in rows))


@router.post("/import/{batch}")
def import_confirm(admin: AdminDep, form: AdminForm, batch: str):
    db = admin.db

    def store():
        row = db.execute("DELETE FROM imports WHERE id = ? RETURNING content", (batch,)).fetchone()
        if not row:
            raise HTTPException(404, "Этот импорт уже выполнен или устарел. Загрузите файл заново.")
        csv_import.store(db, csv_import.parse(db, row["content"]))

    atomic(db, store)
    return go("/people?verification=draft&done=import")


# Interface strings and page texts

@router.get("/texts")
def texts(admin: AdminDep, q: str = ""):
    edited = {r[0] for r in admin.db.execute("SELECT DISTINCT key FROM texts")}
    needle = q.strip().lower()
    keys = [k for k in i18n.LOCALES["ru"]
            if not needle or needle in k or any(needle in i18n.LOCALES[lang][k].lower() for lang in LANGS)]
    return admin.render("texts.html", keys=keys, edited=edited, q=q, defaults=i18n.LOCALES)


def text_edit(admin: Admin, key: str, values: dict, error: str = ""):
    return admin.render("text.html", 422 if error else 200, key=key, values=values, error=error,
                        defaults={lang: i18n.LOCALES[lang][key] for lang in LANGS})


@router.get("/texts/{key}")
def text_form(admin: AdminDep, key: str):
    if key not in i18n.LOCALES["ru"]:
        raise HTTPException(404, "Нет такого текста")
    values = dict(admin.db.execute("SELECT lang, value FROM texts WHERE key = ?", (key,)).fetchall())
    return text_edit(admin, key, values)


def text_shape(text: str):
    """What a translation must keep: placeholders and the number of |-separated parts."""
    return sorted(re.findall(r"\{\w+\}", text)), text.count("|")


@router.post("/texts/{key}")
def text_save(admin: AdminDep, form: AdminForm, key: str):
    if key not in i18n.LOCALES["ru"]:
        raise HTTPException(404, "Нет такого текста")
    values = localized_field(form, "value")
    for lang, value in values.items():
        if text_shape(value) != text_shape(i18n.LOCALES[lang][key]):
            return text_edit(admin, key, values, f"{i18n.LABELS[lang]}: сохраните подстановки в фигурных скобках"
                                                 " и число частей, разделённых знаком |.")
    db = admin.db

    def replace():
        db.execute("DELETE FROM texts WHERE key = ?", (key,))
        db.executemany("INSERT INTO texts (key, lang, value) VALUES (?,?,?)",
                       [(key, lang, v) for lang, v in values.items() if v != i18n.LOCALES[lang][key]])

    atomic(db, replace)
    return go("/texts?done=saved")


# Simple lists: categories, regions, medals, memorial places, portraits, quotes

@dataclass(frozen=True)
class Field:
    name: str
    label: str
    kind: str = "text"  # text, long, localized, localized_long, int, float, bool, choice, region, portrait, image, url, slug, date
    required: bool = False
    choices: tuple = ()
    hint: str = ""


@dataclass(frozen=True)
class Entity:
    title: str
    order: str
    fields: tuple[Field, ...]
    label: str = "name"  # column shown in the list


SLUG = Field("slug", "Код", "slug", True, hint="Латинские буквы, цифры и дефис. Используется в адресах и в CSV.")
SORT = Field("sort", "Порядок", "int")
ENTITIES = {
    "categories": Entity("Категории", "sort, id", (
        Field("name", "Название", "localized", True), SLUG,
        Field("description", "Кого объединяет категория", "localized_long"),
        Field("sensitive", "Особые персональные данные", "bool",
              hint="Для публикации людей этой категории потребуется правовое основание."
                   " На уже опубликованные записи не влияет."),
        SORT, Field("active", "Показывать на сайте", "bool"))),
    "regions": Entity("Регионы", "sort, id", (
        Field("name", "Название", "localized", True), SLUG, SORT,
        Field("map_path", "Контур на карте", "long", hint="Путь SVG. Без контура регион виден только в списке."))),
    "medals": Entity("Награды", "sort, id", (Field("name", "Название", "localized", True), SLUG, SORT)),
    "memorials": Entity("Места памяти", "id", (
        Field("name", "Название", "localized", True), Field("description", "Описание", "localized_long"),
        Field("region_id", "Регион", "region"),
        Field("lat", "Широта", "float", hint="Например, 41.3111"),
        Field("lon", "Долгота", "float", hint="Например, 69.2797"),
        Field("source_url", "Источник", "url"), Field("active", "Показывать на сайте", "bool"))),
    "portraits": Entity("Портреты", "id", (
        Field("name", "Кто на снимке", "localized", True),
        Field("filename", "Снимок", "image", True,
              hint="JPEG, PNG или WebP до 10 МБ. Только автор цитаты: фотографию человека, чью память хранит сайт, добавьте в его записи."),
        Field("credit", "Автор снимка и источник", required=True, hint="Показывается рядом со снимком."),
        Field("license", "Лицензия или разрешение", required=True, hint="Например, CC BY-SA 4.0"),
        Field("license_url", "Текст лицензии", "url"), Field("source_url", "Страница снимка", "url", True),
        Field("active", "Показывать на сайте", "bool"))),
    "quotes": Entity("Цитаты", "date DESC, id", (
        Field("text", "Текст, дословно", "long", True),
        Field("lang", "Язык официальной публикации", "choice", True,
              tuple((lang, i18n.LABELS[lang]) for lang in LANGS)),
        Field("author", "Автор", required=True),
        Field("date", "Дата", "date", True, hint="ГГГГ-ММ-ДД"),
        Field("occasion", "Повод"), Field("source_url", "Официальная страница", "url", True),
        Field("portrait_id", "Портрет", "portrait"),
        Field("active", "Показывать на сайте", "bool")), label="text"),
}


def get_entity(entity: str) -> Entity:
    if entity not in ENTITIES:
        raise HTTPException(404, "Нет такого списка")
    return ENTITIES[entity]


EntityDep = Annotated[Entity, Depends(get_entity)]


def parse_field(field: Field, form: FormData):
    """Value for the database; ValueError carries a message for the admin."""
    if field.kind.startswith("localized"):
        value = localized_field(form, field.name)
        if field.required and not value:
            raise ValueError("заполните хотя бы один язык")
        return dumps(value)
    raw = text_field(form, field.name)
    if field.kind == "bool":
        return int(bool(raw))
    if field.required and not raw:
        raise ValueError("обязательное поле")
    if field.kind in ("region", "portrait"):
        return to_int(raw)
    if field.kind == "int":
        if not re.fullmatch(r"-?\d{1,6}|", raw, re.ASCII):
            raise ValueError("нужно целое число")
        return int(raw or 0)
    if not raw:
        return None if field.kind == "float" else ""
    if field.kind == "float":
        limit = 90 if field.name == "lat" else 180
        try:
            number = float(raw.replace(",", "."))
        except ValueError:
            number = None
        if number is None or not -limit <= number <= limit:
            raise ValueError(f"нужно число от -{limit} до {limit}")
        return number
    if field.kind == "date":
        try:
            raw = people.parse_date(raw)
        except ValueError:
            raw = ""
        if len(raw) != 10:
            raise ValueError("нужна полная дата")
    if field.kind == "slug" and not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", raw):
        raise ValueError("только строчные латинские буквы, цифры и дефис")
    if field.kind == "url" and not re.fullmatch(r"https?://[^\s/]+\S*", raw):
        raise ValueError("нужен адрес, который начинается с https://")
    if field.kind == "choice" and raw not in dict(field.choices):
        raise ValueError("выберите из списка")
    return raw


def entity_form(admin: Admin, name: str, entity: Entity, row, errors=None):
    return admin.render("entity_form.html", 422 if errors else 200, name=name, entity=entity, row=row,
                        errors=errors or [],
                        portraits=admin.db.execute("SELECT * FROM portraits ORDER BY id").fetchall(),
                        regions=admin.db.execute("SELECT * FROM regions ORDER BY sort, id").fetchall())


@router.get("/lists/{entity}")
def entity_list(admin: AdminDep, spec: EntityDep, entity: str):
    rows = admin.db.execute(f"SELECT * FROM {entity} ORDER BY {spec.order}").fetchall()
    return admin.render("entity_list.html", name=entity, entity=spec, rows=[dict(r) for r in rows])


@router.get("/lists/{entity}/new")
def entity_new(admin: AdminDep, spec: EntityDep, entity: str):
    return entity_form(admin, entity, spec, {"id": None, "active": 1})


@router.get("/lists/{entity}/{row_id}")
def entity_edit(admin: AdminDep, spec: EntityDep, entity: str, row_id: Id):
    return entity_form(admin, entity, spec, dict(admin.one(f"SELECT * FROM {entity} WHERE id = ?", row_id)))


@router.post("/lists/{entity}/new")
def entity_create(admin: AdminDep, form: AdminForm, spec: EntityDep, entity: str):
    return entity_save(admin, form, spec, entity, {})


@router.post("/lists/{entity}/{row_id}")
def entity_update(admin: AdminDep, form: AdminForm, spec: EntityDep, entity: str, row_id: Id):
    return entity_save(admin, form, spec, entity, dict(admin.one(f"SELECT * FROM {entity} WHERE id = ?", row_id)))


def read_image(form: FormData, name: str) -> tuple[bytes, str]:
    """Uploaded picture and its suffix; empty when no file was chosen."""
    upload = form.get(name)
    content = upload.file.read(MAX_FILE + 1) if isinstance(upload, UploadFile) else b""
    if not content:
        return b"", ""
    kind = sniff(content)
    if len(content) > MAX_FILE or not kind or not kind[0].startswith("image/"):
        raise ValueError("нужен файл JPEG, PNG или WebP до 10 МБ")
    return content, kind[1]


def entity_save(admin: Admin, form: FormData, spec: Entity, entity: str, old: dict):
    """Insert or update a row; `old` is empty for a new one."""
    values, errors, row_id = {}, [], old.get("id")
    image, new_file, old_file = b"", None, None
    for field in spec.fields:
        try:
            if field.kind == "image":
                image, suffix = read_image(form, field.name)
                values[field.name] = secrets.token_hex(16) + suffix if image else old.get(field.name, "")
                if not values[field.name]:
                    raise ValueError("выберите файл")
                if image:
                    folder = admin.request.app.state.settings.documents_dir
                    new_file, old_file = folder / values[field.name], old.get(field.name) and folder / old[field.name]
            else:
                values[field.name] = parse_field(field, form)
        except ValueError as e:
            localized = field.kind.startswith("localized")
            values[field.name] = (old.get(field.name, "") if field.kind == "image" else
                                  dumps(localized_field(form, field.name)) if localized else text_field(form, field.name))
            errors.append(f"{field.label}: {e}.")
    if not errors:
        if row_id is None:
            sql = f"INSERT INTO {entity} ({', '.join(values)}) VALUES ({', '.join(':' + c for c in values)})"
        else:
            sql = f"UPDATE {entity} SET {', '.join(f'{c} = :{c}' for c in values)} WHERE id = :id"
        if new_file:
            new_file.write_bytes(image)
        try:
            with admin.db as db:
                db.execute(sql, values | {"id": row_id})
            if old_file:
                old_file.unlink(missing_ok=True)
            return go(f"/lists/{entity}?done=saved")
        except sqlite3.IntegrityError as e:
            if new_file:
                new_file.unlink()
            errors.append("Такой код уже есть." if "UNIQUE" in str(e) else "Выбранного значения больше нет.")
    return entity_form(admin, entity, spec, values | {"id": row_id}, errors)


@router.post("/lists/{entity}/{row_id}/delete")
def entity_delete(admin: AdminDep, form: AdminForm, spec: EntityDep, entity: str, row_id: Id):
    row = dict(admin.one(f"SELECT * FROM {entity} WHERE id = ?", row_id))
    try:
        with admin.db as db:
            db.execute(f"DELETE FROM {entity} WHERE id = ?", (row_id,))
    except sqlite3.IntegrityError:
        return entity_form(admin, entity, spec, row, ["Нельзя удалить: на это значение ссылаются другие записи."])
    for field in spec.fields:
        if field.kind == "image":
            (admin.request.app.state.settings.documents_dir / row[field.name]).unlink(missing_ok=True)
    return go(f"/lists/{entity}?done=deleted")

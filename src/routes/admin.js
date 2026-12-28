// Admin panel (in Russian): /admin
import { randomBytes } from "node:crypto";
import { Hono } from "hono";
import { deleteCookie, getCookie, setCookie } from "hono/cookie";
import * as csv from "../csv.js";
import { dumps, marks } from "../db.js";
import { fail, fileResponse, html, id, requestView, textField, toInt, readForm } from "../http.js";
import { LABELS, LOCALES } from "../i18n.js";
import * as people from "../people.js";
import { CREDIT_LIMIT, photoFiles, store as storePhoto } from "../photos.js";
import { ADMIN_BODY_LIMIT, PUBLIC_BODY_LIMIT, SESSION_COOKIE, SESSION_SECONDS, same, visitorKey } from "../security.js";
import { LANGS } from "../translit.js";
import { env as templates } from "../views.js";
import { documentResponse } from "./public.js";

const MAX_FILE = 10 * 1024 * 1024;
// A stored value holds at most 2 MB, and a checked CSV file is kept until it is confirmed.
const MAX_CSV = 1_900_000;
const LEGAL_BASIS_LABELS = {
  "": "Не указано", heirs_consent: "Согласие наследников", own_consent: "Согласие самого человека",
  official_publication: "Официальная публикация" };
const VERIFICATION_LABELS = { draft: "Черновик", verified: "Проверено", published: "Опубликовано" };
const ACTION_LABELS = {
  created: "Создано", imported: "Импортировано", suggested: "Создано из заявки", updated: "Изменено",
  draft: "Возвращено в черновики", verified: "Проверено", published: "Опубликовано", unpublished: "Снято с публикации",
  document: "Документ опубликован", photo: "Фотография добавлена", photo_shown: "Фотография показана",
  photo_hidden: "Фотография скрыта", photo_deleted: "Фотография удалена" };
const FIELD_LABELS = {
  name: "Имя", rank: "Звание или должность", unit: "Место службы или работы", cause: "Обстоятельства гибели",
  bio: "Биография", birth: "Дата рождения", death: "Дата смерти", status: "Статус", category_id: "Категория",
  region_id: "Регион", sources: "Источники", legal_basis: "Правовое основание", legal_note: "Пояснение к основанию",
  medals: "Награды", memorials: "Места памяти" };
// Facts in free text, scans and messages cannot be detected by the program, so whoever makes them public confirms.
const CONFIRMATION = "Проверено: здесь нет сведений о здоровье, репрессиях, судимости и других особых данных," +
  " либо на их публикацию есть согласие или они опубликованы официально.";
const NOT_CONFIRMED = "Подтвердите, что особые персональные данные проверены.";
for (const [name, value] of Object.entries({
  LANGS, VERIFICATION_LABELS, ACTION_LABELS, FIELD_LABELS, LEGAL_BASIS_LABELS, CONFIRMATION })) {
  templates.addGlobal(name, value);
}

const DONE = {
  saved: "Сохранено.", deleted: "Удалено.", created: "Создан черновик. Проверьте сведения и источники.",
  state: "Состояние изменено.", erased: "Значения и пояснение стёрты.", bulk: "Готово.",
  import: "Импорт завершён, записи добавлены как черновики." };

const page = (c, template, context = {}, status = 200) =>
  html(c, `admin/${template}.njk`, { request: requestView(c), ...context }, status);

function render(c, template, context = {}, status = 200) {
  const counts = c.env.db.get("SELECT (SELECT count(*) FROM suggestions WHERE status = 'new') AS suggestions," +
    " (SELECT count(*) FROM messages WHERE status = 'new') AS messages");
  return page(c, template, {
    csrf: c.var.csrf, waiting: [counts.suggestions, counts.messages], entities: ENTITIES,
    done: DONE[c.req.query("done")] ?? "", ...context }, status);
}

function one(c, sql, ...args) {
  const row = c.env.db.get(sql, ...args);
  if (!row) throw fail(404, "Запись не найдена");
  return row;
}

const go = (c, path) => c.redirect(`/admin${path}`, 303);

export const router = new Hono();

// Sign in

function loginPage(c, error = "", status = 200) {
  const { enabled } = c.env.auth;
  return page(c, "login", { enabled, error }, enabled ? status : 503);
}

router.get("/login", (c) => loginPage(c));

router.post("/login", async (c) => {
  const form = await readForm(c, PUBLIC_BODY_LIMIT);
  const { auth, limiter, db, settings } = c.env;
  if (!auth.enabled) return loginPage(c);
  const client = visitorKey(c.req.header("cf-connecting-ip") ?? "");
  if (!limiter.allow("login", client, 10, 900)) return loginPage(c, "Слишком много попыток. Попробуйте через 15 минут.", 429);
  const password = form.get("password");
  if (!auth.check(textField(form, "username"), typeof password === "string" ? password : "")) {
    return loginPage(c, "Неверное имя или пароль.", 401);
  }
  setCookie(c, SESSION_COOKIE, auth.newSession(db), {
    maxAge: SESSION_SECONDS, path: "/admin", httpOnly: true, sameSite: "Strict", secure: settings.cookieSecure });
  return go(c, "");
});

// Everything below needs a session; a form is read only after that check, and must carry its token.
router.use("*", async (c, next) => {
  const csrf = c.env.auth.csrfToken(c.env.db, getCookie(c, SESSION_COOKIE));
  if (!csrf) return c.redirect("/admin/login", 303);
  c.set("csrf", csrf);
  if (c.req.method === "POST") {
    const form = await readForm(c, ADMIN_BODY_LIMIT);
    const token = form.get("csrf");
    if (typeof token !== "string" || !same(token, csrf)) throw fail(403, "Форма устарела. Откройте страницу заново.");
    c.set("form", form);
  }
  await next();
});

router.post("/logout", (c) => {
  c.env.auth.endSession(c.env.db, c.var.csrf);
  deleteCookie(c, SESSION_COOKIE, { path: "/admin" });
  return go(c, "/login");
});

router.get("/", (c) => {
  const counts = Object.fromEntries(c.env.db.all("SELECT verification, count(*) AS n FROM people GROUP BY verification")
    .map((r) => [r.verification, r.n]));
  const contactSet = c.env.db.value("SELECT count(DISTINCT key) FROM texts WHERE value <> ''" +
    " AND key IN ('operator.name', 'operator.contact')") === 2;
  return render(c, "dashboard", { counts, contact_set: contactSet });
});

// People

function localizedField(form, name) {
  const values = {};
  for (const lang of LANGS) {
    const value = textField(form, `${name}.${lang}`);
    if (value) values[lang] = value;
  }
  return values;
}

const ADMIN_PAGE_SIZE = 100;
const LEGAL_FILTER = { missing: "Не указано", set: "Указано" };
const BULK_ACTIONS = {
  legal: "Указать правовое основание", verified: "Отметить проверенными", published: "Опубликовать",
  draft: "Снять с публикации, вернуть в черновики", delete: "Удалить" };

// Filters of the people list from a query string or a form, only known values.
function peopleFilters(get) {
  const oneOf = (name, allowed) => (allowed.includes(get(name)) ? get(name) : "");
  return {
    q: String(get("q") ?? "").trim().slice(0, 100), verification: oneOf("verification", people.VERIFICATION),
    category: toInt(get("category")), region: toInt(get("region")), legal: oneOf("legal", Object.keys(LEGAL_FILTER)) };
}

const filterQuery = (filters) => new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString();

router.get("/people", (c) => {
  const { db } = c.env;
  const filters = peopleFilters((name) => c.req.query(name));
  const number = Math.max(1, toInt(c.req.query("p")) || 1);
  const [rows, total] = people.query(db, { page: number, size: ADMIN_PAGE_SIZE, lang: "ru", ...filters });
  return render(c, "people", {
    people: rows, total, page_number: number, filters, pages: Math.max(1, Math.ceil(total / ADMIN_PAGE_SIZE)),
    actions: BULK_ACTIONS, legal_filter: LEGAL_FILTER, base_query: filterQuery(filters),
    categories: db.all("SELECT * FROM categories ORDER BY sort, id"), regions: db.all("SELECT * FROM regions ORDER BY sort, id"),
  });
});

function bulkAction(form) {
  const action = textField(form, "action");
  if (!Object.hasOwn(BULK_ACTIONS, action)) throw fail(400, "Выберите действие");
  return action;
}

const BULK_COLUMNS = "SELECT id, name, birth, death, verification, legal_basis FROM people p";

const renderReview = (c, action, rows, back, errors = [], basis = "", note = "") =>
  render(c, "bulk_review", {
    action, label: BULK_ACTIONS[action], rows, back, errors, basis, note,
    bases: Object.entries(LEGAL_BASIS_LABELS).filter(([k]) => k),
  }, errors.length ? 422 : 200);

// Shows what is about to happen; the reviewed ids, not the filter, go on to /people/bulk.
router.post("/people/bulk/review", (c) => {
  const { db } = c.env;
  const form = c.var.form;
  const action = bulkAction(form);
  const filters = peopleFilters((name) => form.get(name));
  let condition, args;
  if (form.get("scope") === "all") [condition, args] = people.conditions(filters);
  else {
    condition = "p.id IN (SELECT value FROM json_each(?))";
    args = [dumps(form.getAll("id").map(toInt).filter(Boolean))];
  }
  const rows = db.all(`${BULK_COLUMNS} WHERE ${condition} ORDER BY ${people.order("surname", "ru")}`, ...args);
  if (!rows.length) throw fail(400, "Не выбрано ни одной записи");
  return renderReview(c, action, rows, filterQuery(filters));
});

router.post("/people/bulk", (c) => {
  const { db, files } = c.env;
  const form = c.var.form;
  const action = bulkAction(form);
  if (action === "published" && !form.get("confirmed")) throw fail(400, NOT_CONFIRMED);
  // The review page sends one comma-separated field.
  const ids = form.getAll("id").flatMap((value) => String(value).split(",")).map(toInt).filter(Boolean);
  const rows = db.all(`${BULK_COLUMNS} WHERE p.id IN (SELECT value FROM json_each(?)) ORDER BY ${people.order("surname", "ru")}`, dumps(ids));
  const before = new URLSearchParams(textField(form, "back"));
  const back = filterQuery(peopleFilters((name) => before.get(name)));
  const basis = textField(form, "legal_basis");
  const note = textField(form, "legal_note");
  if (action === "legal" && (!people.LEGAL_BASES.includes(basis) || !basis || !note)) {
    return renderReview(c, action, rows, back, ["Выберите основание и напишите пояснение."], basis, note);
  }
  if (action === "delete" && textField(form, "count") !== String(rows.length)) {
    return renderReview(c, action, rows, back, [`Чтобы удалить записи, введите их число: ${rows.length}.`]);
  }
  const failed = [];
  db.tx(() => {
    for (const row of rows) {
      let problems = [];
      if (action === "delete") files.remove(...people.remove(db, row.id, Boolean(form.get("suggestions"))));
      else if (action === "legal") {
        if (!people.setLegal(db, row.id, basis, note, Boolean(form.get("replace")))) {
          problems = [`Основание уже указано: ${LEGAL_BASIS_LABELS[row.legal_basis].toLowerCase()}.`];
        }
      } else problems = people.setVerification(db, row.id, action);
      if (problems.length) failed.push([row.id, people.displayName(row.name), problems]);
    }
  });
  if (failed.length) return render(c, "bulk_failed", { failed, changed: rows.length - failed.length, back }, 422);
  return go(c, back ? `/people?${back}&done=bulk` : "/people?done=bulk");
});

// `person` is a row or an equal object of submitted values; its id is null for a new record.
function personForm(c, person, { errors = [], status = 200, medals, memorials, note = "" } = {}) {
  const { db, settings } = c.env;
  const pid = person.id;
  return render(c, "person", {
    p: person, errors, note,
    medals: medals ?? (pid ? people.medalIds(db, pid) : []),
    memorials: memorials ?? (pid ? people.memorialIds(db, pid) : []),
    all_medals: db.all("SELECT * FROM medals ORDER BY sort, id"),
    all_memorials: db.all("SELECT * FROM memorials ORDER BY id"),
    categories: db.all("SELECT * FROM categories ORDER BY sort, id"),
    regions: db.all("SELECT * FROM regions ORDER BY sort, id"),
    problems: pid ? people.publishProblems(db, pid) : [],
    photo: db.get("SELECT * FROM photos WHERE person_id = ?", pid),
    show_uncleared: settings.showUncleared,
    documents: db.all("SELECT * FROM documents WHERE person_id = ? ORDER BY id", pid),
    history: db.all("SELECT * FROM history WHERE person_id = ? ORDER BY id DESC", pid).map((h) => {
      const changes = Object.entries(JSON.parse(h.fields));
      return { ...h, changes, erasable: Boolean(h.note) || changes.some(([, change]) => change) };
    }),
  }, status);
}

const BLANK = {
  id: null, name: "{}", rank: "{}", unit: "{}", cause: "{}", bio: "{}", birth: null, death: null, status: "fallen",
  category_id: null, region_id: null, sources_text: "", legal_basis: "", legal_note: "", verification: "draft" };

function loadPerson(c, personId) {
  const row = one(c, "SELECT * FROM people WHERE id = ?", personId);
  return { ...row, sources_text: people.formatSources(row.sources) };
}

router.get("/people/new", (c) => personForm(c, BLANK));
router.get("/people/:person", (c) => personForm(c, loadPerson(c, id(c, "person"))));

class PublishBlocked extends Error {
  constructor(problems) {
    super("blocked");
    this.problems = problems;
  }
}

const isConstraint = (e) => /constraint/i.test(e?.message ?? "");

function savePerson(c, old) {
  const { db } = c.env;
  const form = c.var.form;
  let errors = [];
  const data = Object.fromEntries(people.LOCALIZED.map((f) => [f, localizedField(form, f)]));
  if (!Object.keys(data.name).length) errors.push("Укажите имя хотя бы на одном языке.");
  for (const [f, label] of [["birth", "Дата рождения"], ["death", "Дата смерти"]]) {
    try {
      data[f] = people.parseDate(textField(form, f));
    } catch (e) {
      if (!(e instanceof people.Invalid)) throw e;
      data[f] = null;
      errors.push(`${label}: введите 1943, 05.1943 или 09.05.1943.`);
    }
  }
  if (!people.datesInOrder(data.birth, data.death)) errors.push("Дата смерти раньше даты рождения.");
  data.status = textField(form, "status");
  data.legal_basis = textField(form, "legal_basis");
  data.legal_note = textField(form, "legal_note");
  if (!people.STATUSES.includes(data.status) || !people.LEGAL_BASES.includes(data.legal_basis)) {
    errors.push("Выберите статус и основание из списка.");
  }
  data.category_id = toInt(textField(form, "category_id"));
  data.region_id = toInt(textField(form, "region_id"));
  if (!data.category_id) errors.push("Выберите категорию.");
  const sourcesText = textField(form, "sources");
  try {
    data.sources = people.parseSources(sourcesText);
  } catch (e) {
    if (!(e instanceof people.Invalid)) throw e;
    data.sources = [];
    errors.push(`Источники: неверный адрес «${e.message}».`);
  }
  const [medals, memorials] = ["medals", "memorials"].map((k) => form.getAll(k).map(toInt).filter(Boolean));
  const note = textField(form, "note");
  if (old?.verification === "published" && !form.get("confirmed")) errors.push(NOT_CONFIRMED);

  if (!errors.length) {
    try {
      const pid = db.tx(() => {
        const saved = people.save(db, data, old?.id ?? null, { medals, memorials, note });
        if (old && old.verification !== "draft") {
          const problems = people.publishProblems(db, saved);
          if (problems.length) throw new PublishBlocked(problems);
        }
        return saved;
      });
      return go(c, `/people/${pid}?done=saved`);
    } catch (e) {
      if (e instanceof PublishBlocked) {
        errors = [...e.problems, "Запись уже проверена или опубликована, поэтому без этого её нельзя сохранить."];
      } else if (isConstraint(e)) errors = ["Выбранного значения больше нет в справочнике. Обновите страницу."];
      else throw e;
    }
  }
  const shown = {
    ...data, ...Object.fromEntries(people.LOCALIZED.map((f) => [f, dumps(data[f])])),
    id: old?.id ?? null, verification: old?.verification ?? "draft", sources_text: sourcesText,
    birth: textField(form, "birth"), death: textField(form, "death") };
  return personForm(c, shown, { errors, status: 422, medals, memorials, note });
}

router.post("/people/new", (c) => savePerson(c, null));
router.post("/people/:person", (c) => savePerson(c, loadPerson(c, id(c, "person"))));

router.post("/people/:person/state", (c) => {
  const { db } = c.env;
  const personId = id(c, "person");
  const person = loadPerson(c, personId);
  const state = textField(c.var.form, "state");
  if (!people.VERIFICATION.includes(state)) throw fail(400, "Неизвестное состояние");
  if (state === "published" && !c.var.form.get("confirmed")) return personForm(c, person, { errors: [NOT_CONFIRMED], status: 422 });
  const problems = db.tx(() => people.setVerification(db, personId, state));
  if (problems.length) return personForm(c, person, { errors: problems, status: 422 });
  return go(c, `/people/${personId}?done=state`);
});

router.post("/people/:person/delete", (c) => {
  const { db, files } = c.env;
  const personId = id(c, "person");
  db.tx(() => files.remove(...people.remove(db, personId, Boolean(c.var.form.get("suggestions")))));
  return go(c, "/people?done=deleted");
});

// Erase old and new values and the note; which fields changed stays known.
router.post("/history/:entry/erase", (c) => {
  const entryId = id(c, "entry");
  const row = one(c, "SELECT * FROM history WHERE id = ?", entryId);
  const emptied = Object.fromEntries(Object.keys(JSON.parse(row.fields)).map((k) => [k, null]));
  c.env.db.run("UPDATE history SET fields = ?, note = '' WHERE id = ?", dumps(emptied), entryId);
  return go(c, `/people/${row.person_id}?done=erased#history`);
});

// Documents

// The type of a file by its first bytes: [mime, suffix] or null.
function sniff(content) {
  const starts = (...bytes) => bytes.every((b, i) => content[i] === b);
  const text = (from, to) => String.fromCharCode(...content.slice(from, to));
  if (starts(0xff, 0xd8, 0xff)) return ["image/jpeg", ".jpg"];
  if (starts(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a)) return ["image/png", ".png"];
  if (text(0, 5) === "%PDF-") return ["application/pdf", ".pdf"];
  if (text(0, 4) === "RIFF" && text(8, 12) === "WEBP") return ["image/webp", ".webp"];
  return null;
}

const readUpload = async (form, name) => {
  const upload = form.get(name);
  return upload && typeof upload !== "string" ? new Uint8Array(await upload.arrayBuffer()) : new Uint8Array();
};

router.post("/people/:person/documents", async (c) => {
  const { db, files } = c.env;
  const personId = id(c, "person");
  const person = loadPerson(c, personId);
  const form = c.var.form;
  const title = localizedField(form, "title");
  const rights = textField(form, "rights_note");
  const content = await readUpload(form, "file");
  const kind = sniff(content);
  const errors = [];
  if (!Object.keys(title).length) errors.push("Документ: укажите название.");
  if (!rights) errors.push("Документ: укажите, на каком праве публикуется скан.");
  if (content.length > MAX_FILE) errors.push("Документ: файл больше 10 МБ.");
  else if (!kind) errors.push("Документ: нужен файл JPEG, PNG, WebP или PDF.");
  if (errors.length) return personForm(c, person, { errors, status: 422 });
  const [mime, suffix] = kind;
  const filename = randomBytes(16).toString("hex") + suffix;
  db.tx(() => {
    files.write("documents/" + filename, content);
    db.run("INSERT INTO documents (person_id, title, filename, mime, rights_note) VALUES (?,?,?,?,?)",
      personId, dumps(title), filename, mime, rights);
  });
  return go(c, `/people/${personId}?done=saved#documents`);
});

router.get("/documents/:document", (c) =>
  documentResponse(c, one(c, "SELECT * FROM documents WHERE id = ?", id(c, "document"))));

router.post("/documents/:document", (c) => {
  const { db, files } = c.env;
  const documentId = id(c, "document");
  const row = one(c, "SELECT * FROM documents WHERE id = ?", documentId);
  const action = textField(c.var.form, "action");
  if (action === "publish" && !c.var.form.get("confirmed")) {
    return personForm(c, loadPerson(c, row.person_id), { errors: [NOT_CONFIRMED], status: 422 });
  }
  db.tx(() => {
    if (action === "delete") {
      db.run("DELETE FROM documents WHERE id = ?", documentId);
      files.remove("documents/" + row.filename);
    } else if (action === "publish" || action === "hide") {
      db.run("UPDATE documents SET published = ? WHERE id = ?", Number(action === "publish"), documentId);
      if (action === "publish" && !row.published) people.record(db, row.person_id, "document", { isPublic: true });
    } else throw fail(400, "Неизвестное действие");
  });
  return go(c, `/people/${row.person_id}?done=saved#documents`);
});

// Photograph of a person

// Also of drafts and hidden ones, unlike the public address.
router.get("/photos/:photo", (c) => {
  const row = one(c, "SELECT file FROM photos WHERE id = ?", id(c, "photo"));
  return fileResponse(c, `photos/${row.file}-large.webp`);
});

// Uploaded picture and its suffix; empty when no file was chosen.
async function readImage(form, name) {
  const content = await readUpload(form, name);
  if (!content.length) return [content, ""];
  const kind = sniff(content);
  if (content.length > MAX_FILE || !kind?.[0].startsWith("image/")) {
    throw new people.Invalid("нужен файл JPEG, PNG или WebP до 10 МБ");
  }
  return [content, kind[1]];
}

router.post("/people/:person/photo", async (c) => {
  const { db, files, settings } = c.env;
  const personId = id(c, "person");
  const person = loadPerson(c, personId);
  const form = c.var.form;
  const action = textField(form, "action");
  const makesPublic = ["upload", "show"].includes(action) && person.verification === "published";
  const errors = makesPublic && !form.get("confirmed") ? [NOT_CONFIRMED] : [];
  if (action === "upload" && !errors.length) {
    const values = Object.fromEntries(["source_url", "license", "credit"].map((f) => [f, textField(form, f)]));
    try {
      const [content] = await readImage(form, "file");
      if (!content.length) throw new Error("выберите файл");
      if (!values.credit || values.credit.length > CREDIT_LIMIT) {
        throw new Error(`укажите автора или владельца снимка, не больше ${CREDIT_LIMIT} знаков`);
      }
      if (!/^(https?:\/\/[^\s/]+\S*)?$/.test(values.source_url)) throw new Error("адрес источника должен начинаться с https://");
      values.license ||= "unclear";
      await storePhoto(db, files, settings.images, personId, content, values);
      people.record(db, personId, "photo", { note: values.source_url });
    } catch (e) {
      errors.push(`Фотография: ${e.message}.`);
    }
  }
  if (errors.length) return personForm(c, person, { errors, status: 422 });
  if (action !== "upload") {
    const row = one(c, "SELECT * FROM photos WHERE person_id = ?", personId);
    const done = { delete: "photo_deleted", show: "photo_shown", hide: "photo_hidden" }[action];
    if (!done) throw fail(400, "Неизвестное действие");
    db.tx(() => {
      if (action === "delete") {
        db.run("DELETE FROM photos WHERE id = ?", row.id);
        files.remove(...photoFiles(row.file));
      } else db.run("UPDATE photos SET hidden = ? WHERE id = ?", Number(action === "hide"), row.id);
      people.record(db, personId, done);
    });
  }
  return go(c, `/people/${personId}?done=saved#photo`);
});

// Review queue

router.get("/suggestions", (c) => {
  const status = c.req.query("status") ?? "new";
  const rows = c.env.db.all(
    "SELECT s.*, p.name AS person_name, c.name AS category_name, r.name AS region_name FROM suggestions s" +
    " LEFT JOIN people p ON p.id = s.person_id" +
    " LEFT JOIN categories c ON c.id = json_extract(s.payload, '$.category_id')" +
    " LEFT JOIN regions r ON r.id = json_extract(s.payload, '$.region_id')" +
    " WHERE s.status = ? ORDER BY s.kind = 'removal' DESC, s.id LIMIT 200", status);
  return render(c, "suggestions", { rows: rows.map((s) => ({ ...s, d: JSON.parse(s.payload) })), status });
});

router.post("/suggestions/:suggestion", (c) => {
  const { db } = c.env;
  const suggestionId = id(c, "suggestion");
  const row = one(c, "SELECT * FROM suggestions WHERE id = ?", suggestionId);
  const action = textField(c.var.form, "action");
  if (action === "delete") {
    db.run("DELETE FROM suggestions WHERE id = ?", suggestionId);
    return go(c, "/suggestions?done=deleted");
  }
  if (action !== "approve" && action !== "reject") throw fail(400, "Неизвестное действие");
  const created = db.tx(() => {
    // The status condition makes a double click harmless.
    const { changes } = db.run(
      "UPDATE suggestions SET status = ?, decided_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'new'",
      action === "approve" ? "approved" : "rejected", suggestionId);
    if (!changes || action !== "approve" || row.kind !== "person") return null;
    let pid;
    try {
      pid = people.save(db, people.fromSuggestion(row), null, { action: "suggested" });
    } catch (e) {
      if (isConstraint(e)) throw fail(409, "Категория или регион из заявки удалены из справочника");
      throw e;
    }
    db.run("UPDATE suggestions SET person_id = ? WHERE id = ?", pid, suggestionId);
    return pid;
  });
  return go(c, created ? `/people/${created}?done=created` : "/suggestions?done=saved");
});

router.get("/messages", (c) => {
  const status = c.req.query("status") ?? "new";
  const rows = c.env.db.all("SELECT m.*, p.name AS person_name FROM messages m LEFT JOIN people p ON p.id = m.person_id" +
    " WHERE m.status = ? ORDER BY m.id DESC LIMIT 200", status);
  return render(c, "messages", { rows, status });
});

router.post("/messages/:message", (c) => {
  const messageId = id(c, "message");
  const row = one(c, "SELECT * FROM messages WHERE id = ?", messageId);
  const action = textField(c.var.form, "action");
  if (action === "published" && !c.var.form.get("confirmed")) throw fail(400, NOT_CONFIRMED);
  if (action === "delete") c.env.db.run("DELETE FROM messages WHERE id = ?", messageId);
  else if (action === "published" || action === "hidden") c.env.db.run("UPDATE messages SET status = ? WHERE id = ?", action, messageId);
  else throw fail(400, "Неизвестное действие");
  return go(c, `/messages?status=${row.status}&done=saved`);
});

// CSV import

router.get("/import", (c) => {
  const slugs = Object.fromEntries(["categories", "regions", "medals"].map((table) =>
    [table, c.env.db.all(`SELECT slug FROM ${table} ORDER BY sort, id`).map((r) => r.slug)]));
  return render(c, "import", { slugs });
});

router.get("/import/template.csv", (c) =>
  c.body(csv.template(), 200, {
    "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": 'attachment; filename="people-template.csv"' }));

// Dry run: nothing is added to people until the preview is confirmed.
router.post("/import", async (c) => {
  const { db } = c.env;
  const upload = c.var.form.get("file");
  let text, rows;
  try {
    if (!upload || typeof upload === "string" || !upload.name) throw new csv.CsvError("Выберите файл CSV.");
    if (upload.size > MAX_CSV) throw new csv.CsvError("Файл больше 1,9 МБ. Разделите его на части.");
    text = csv.decode(await upload.arrayBuffer());
    rows = csv.parse(db, text);
  } catch (e) {
    if (!(e instanceof csv.CsvError)) throw e;
    return render(c, "import_preview", { error: e.message, rows: [], valid: 0 }, 422);
  }
  const batch = randomBytes(16).toString("base64url");
  db.run("INSERT INTO imports (id, content) VALUES (?, ?)", batch, text);
  return render(c, "import_preview", { rows, batch, error: "", valid: rows.filter((r) => !r.errors.length).length });
});

router.post("/import/:batch", (c) => {
  const { db } = c.env;
  db.tx(() => {
    const [row] = db.all("DELETE FROM imports WHERE id = ? RETURNING content", c.req.param("batch"));
    if (!row) throw fail(404, "Этот импорт уже выполнен или устарел. Загрузите файл заново.");
    csv.store(db, csv.parse(db, row.content));
  });
  return go(c, "/people?verification=draft&done=import");
});

// Interface strings and page texts

router.get("/texts", (c) => {
  const q = c.req.query("q") ?? "";
  const edited = c.env.db.all("SELECT DISTINCT key FROM texts").map((r) => r.key);
  const needle = q.trim().toLowerCase();
  const keys = Object.keys(LOCALES.ru).filter((k) =>
    !needle || k.includes(needle) || LANGS.some((lang) => LOCALES[lang][k].toLowerCase().includes(needle)));
  return render(c, "texts", { keys, edited, q, defaults: LOCALES });
});

const defaultsOf = (key) => Object.fromEntries(LANGS.map((lang) => [lang, LOCALES[lang][key]]));

const textEdit = (c, key, values, error = "") =>
  render(c, "text", { key, values, error, defaults: defaultsOf(key) }, error ? 422 : 200);

function textKey(c) {
  const key = c.req.param("key");
  if (!Object.hasOwn(LOCALES.ru, key)) throw fail(404, "Нет такого текста");
  return key;
}

router.get("/texts/:key", (c) => {
  const key = textKey(c);
  const values = Object.fromEntries(c.env.db.all("SELECT lang, value FROM texts WHERE key = ?", key).map((r) => [r.lang, r.value]));
  return textEdit(c, key, values);
});

// What a translation must keep: placeholders and the number of |-separated parts.
const textShape = (text) => JSON.stringify([(text.match(/\{\w+\}/g) ?? []).sort(), text.split("|").length]);

router.post("/texts/:key", (c) => {
  const key = textKey(c);
  const { db } = c.env;
  const values = localizedField(c.var.form, "value");
  for (const [lang, value] of Object.entries(values)) {
    if (textShape(value) !== textShape(LOCALES[lang][key])) {
      return textEdit(c, key, values, `${LABELS[lang]}: сохраните подстановки в фигурных скобках` +
        " и число частей, разделённых знаком |.");
    }
  }
  db.tx(() => {
    db.run("DELETE FROM texts WHERE key = ?", key);
    for (const [lang, v] of Object.entries(values)) {
      if (v !== LOCALES[lang][key]) db.run("INSERT INTO texts (key, lang, value) VALUES (?,?,?)", key, lang, v);
    }
  });
  return go(c, "/texts?done=saved");
});

// Simple lists: categories, regions, medals, memorial places, portraits, quotes

const field = (name, label, kind = "text", more = {}) =>
  ({ name, label, kind, required: false, choices: [], hint: "", ...more });
const entity = (title, order, fields, label = "name") => ({ title, order, fields, label });

const SLUG = field("slug", "Код", "slug", { required: true, hint: "Латинские буквы, цифры и дефис. Используется в адресах и в CSV." });
const SORT = field("sort", "Порядок", "int");
const NAME = field("name", "Название", "localized", { required: true });
const SHOWN = field("active", "Показывать на сайте", "bool");
export const ENTITIES = {
  categories: entity("Категории", "sort, id", [
    NAME, SLUG,
    field("description", "Кого объединяет категория", "localized_long"),
    field("sensitive", "Особые персональные данные", "bool", {
      hint: "Для публикации людей этой категории потребуется правовое основание. На уже опубликованные записи не влияет." }),
    SORT, SHOWN]),
  regions: entity("Регионы", "sort, id", [
    NAME, SLUG, SORT,
    field("map_path", "Контур на карте", "long", { hint: "Путь SVG. Без контура регион виден только в списке." })]),
  medals: entity("Награды", "sort, id", [NAME, SLUG, SORT]),
  memorials: entity("Места памяти", "id", [
    NAME, field("description", "Описание", "localized_long"),
    field("region_id", "Регион", "region"),
    field("lat", "Широта", "float", { hint: "Например, 41.3111" }),
    field("lon", "Долгота", "float", { hint: "Например, 69.2797" }),
    field("source_url", "Источник", "url"), SHOWN]),
  portraits: entity("Портреты", "id", [
    field("name", "Кто на снимке", "localized", { required: true }),
    field("filename", "Снимок", "image", { required: true,
      hint: "JPEG, PNG или WebP до 10 МБ. Только автор цитаты: фотографию человека, чью память хранит сайт, добавьте в его записи." }),
    field("credit", "Автор снимка и источник", "text", { required: true, hint: "Показывается рядом со снимком." }),
    field("license", "Лицензия или разрешение", "text", { required: true, hint: "Например, CC BY-SA 4.0" }),
    field("license_url", "Текст лицензии", "url"),
    field("source_url", "Страница снимка", "url", { required: true }),
    SHOWN]),
  quotes: entity("Цитаты", "date DESC, id", [
    field("text", "Текст, дословно", "long", { required: true }),
    field("lang", "Язык официальной публикации", "choice", { required: true, choices: LANGS.map((l) => [l, LABELS[l]]) }),
    field("author", "Автор", "text", { required: true }),
    field("date", "Дата", "date", { required: true, hint: "ГГГГ-ММ-ДД" }),
    field("occasion", "Повод"),
    field("source_url", "Официальная страница", "url", { required: true }),
    field("portrait_id", "Портрет", "portrait"),
    SHOWN], "text"),
};

function getEntity(c) {
  const name = c.req.param("entity");
  if (!Object.hasOwn(ENTITIES, name)) throw fail(404, "Нет такого списка");
  return [name, ENTITIES[name]];
}

// Value for the database; Invalid carries a message for the admin.
function parseField(f, form) {
  const bad = (message) => new people.Invalid(message);
  if (f.kind.startsWith("localized")) {
    const value = localizedField(form, f.name);
    if (f.required && !Object.keys(value).length) throw bad("заполните хотя бы один язык");
    return dumps(value);
  }
  let raw = textField(form, f.name);
  if (f.kind === "bool") return Number(Boolean(raw));
  if (f.required && !raw) throw bad("обязательное поле");
  if (f.kind === "region" || f.kind === "portrait") return toInt(raw);
  if (f.kind === "int") {
    if (!/^(-?\d{1,6})?$/.test(raw)) throw bad("нужно целое число");
    return Number(raw || 0);
  }
  if (!raw) return f.kind === "float" ? null : "";
  if (f.kind === "float") {
    const limit = f.name === "lat" ? 90 : 180;
    const number = Number(raw.replace(",", "."));
    if (!(number >= -limit && number <= limit)) throw bad(`нужно число от -${limit} до ${limit}`);
    return number;
  }
  if (f.kind === "date") {
    try {
      raw = people.parseDate(raw);
    } catch {
      raw = "";
    }
    if (raw.length !== 10) throw bad("нужна полная дата");
  }
  if (f.kind === "slug" && !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(raw)) throw bad("только строчные латинские буквы, цифры и дефис");
  if (f.kind === "url" && !/^https?:\/\/[^\s/]+\S*$/.test(raw)) throw bad("нужен адрес, который начинается с https://");
  if (f.kind === "choice" && !f.choices.some(([v]) => v === raw)) throw bad("выберите из списка");
  return raw;
}

const entityForm = (c, name, spec, row, errors = []) =>
  render(c, "entity_form", {
    name, entity: spec, row, errors,
    portraits: c.env.db.all("SELECT * FROM portraits ORDER BY id"),
    regions: c.env.db.all("SELECT * FROM regions ORDER BY sort, id"),
  }, errors.length ? 422 : 200);

router.get("/lists/:entity", (c) => {
  const [name, spec] = getEntity(c);
  return render(c, "entity_list", { name, entity: spec, rows: c.env.db.all(`SELECT * FROM ${name} ORDER BY ${spec.order}`) });
});

router.get("/lists/:entity/new", (c) => {
  const [name, spec] = getEntity(c);
  return entityForm(c, name, spec, { id: null, active: 1 });
});

router.get("/lists/:entity/:row", (c) => {
  const [name, spec] = getEntity(c);
  return entityForm(c, name, spec, one(c, `SELECT * FROM ${name} WHERE id = ?`, id(c, "row")));
});

// Insert or update a row; `old` is empty for a new one.
async function entitySave(c, name, spec, old) {
  const { db, files } = c.env;
  const form = c.var.form;
  const values = {};
  const errors = [];
  const rowId = old.id ?? null;
  let image = null, newFile = null, oldFile = null;
  for (const f of spec.fields) {
    try {
      if (f.kind === "image") {
        const [content, suffix] = await readImage(form, f.name);
        values[f.name] = content.length ? randomBytes(16).toString("hex") + suffix : (old[f.name] ?? "");
        if (!values[f.name]) throw new people.Invalid("выберите файл");
        if (content.length) {
          image = content;
          newFile = "documents/" + values[f.name];
          oldFile = old[f.name] ? "documents/" + old[f.name] : null;
        }
      } else values[f.name] = parseField(f, form);
    } catch (e) {
      if (!(e instanceof people.Invalid)) throw e;
      values[f.name] = f.kind === "image" ? (old[f.name] ?? "")
        : f.kind.startsWith("localized") ? dumps(localizedField(form, f.name)) : textField(form, f.name);
      errors.push(`${f.label}: ${e.message}.`);
    }
  }
  if (!errors.length) {
    const columns = Object.keys(values);
    try {
      db.tx(() => {
        if (newFile) files.write(newFile, image);
        if (rowId === null) db.run(`INSERT INTO ${name} (${columns.join(", ")}) VALUES (${marks(columns)})`, ...Object.values(values));
        else db.run(`UPDATE ${name} SET ${columns.map((x) => `${x} = ?`).join(", ")} WHERE id = ?`, ...Object.values(values), rowId);
        if (oldFile) files.remove(oldFile);
      });
      return go(c, `/lists/${name}?done=saved`);
    } catch (e) {
      if (!isConstraint(e)) throw e;
      errors.push(/unique/i.test(e.message) ? "Такой код уже есть." : "Выбранного значения больше нет.");
    }
  }
  return entityForm(c, name, spec, { ...values, id: rowId }, errors);
}

router.post("/lists/:entity/new", (c) => entitySave(c, ...getEntity(c), {}));
router.post("/lists/:entity/:row", (c) => {
  const [name, spec] = getEntity(c);
  return entitySave(c, name, spec, one(c, `SELECT * FROM ${name} WHERE id = ?`, id(c, "row")));
});

router.post("/lists/:entity/:row/delete", (c) => {
  const [name, spec] = getEntity(c);
  const { db, files } = c.env;
  const rowId = id(c, "row");
  const row = one(c, `SELECT * FROM ${name} WHERE id = ?`, rowId);
  try {
    db.tx(() => {
      db.run(`DELETE FROM ${name} WHERE id = ?`, rowId);
      for (const f of spec.fields) if (f.kind === "image") files.remove("documents/" + row[f.name]);
    });
  } catch (e) {
    if (!isConstraint(e)) throw e;
    return entityForm(c, name, spec, row, ["Нельзя удалить: на это значение ссылаются другие записи."]);
  }
  return go(c, `/lists/${name}?done=deleted`);
});

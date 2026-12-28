// Public pages: /{uz|uz-cyrl|uz-new|ru|en}/...
import { Hono } from "hono";
import { getCookie, setCookie } from "hono/cookie";
import { dumps, marks } from "../db.js";
import { fileResponse, html, id, notFound, readForm, requestView, textField, toInt } from "../http.js";
import { SLUGS, preferredSlug, translator } from "../i18n.js";
import * as people from "../people.js";
import { isPublic } from "../photos.js";
import { PUBLIC_BODY_LIMIT, dayNumber, layFlower, today, visitorKey } from "../security.js";
import { UZBEK } from "../translit.js";
import { env as templates } from "../views.js";

const STORIES_PER_PAGE = 20;
const NAMES_ON_THE_WALL = 240; // a different part of a longer list each day
const MOST_FLOWERS_DRAWN = 90;

// Width and height of static/img/carnation-1.webp and so on.
const STEMS = [[330, 808], [385, 808], [312, 808], [411, 562], [424, 808], [341, 808], [435, 808]];

// Where each laid flower lies, in drawing order: blooms further away cover the stems of the nearer
// ones. A flower never moves when others are added: the heap only grows outwards from the middle.
function laidStems(count) {
  const stems = [];
  for (let i = 0; i < Math.min(count, MOST_FLOWERS_DRAWN); i++) {
    const kind = [0, 1, 4, 6, 2, 5, 3][i % 7];
    const side = ((i * 0.6180339 + 0.5) % 1) - 0.5;
    const x = Math.round(800 + side * Math.min(1640, 300 + 44 * i));
    const depth = ((i * 0.7548777) % 1) * Math.max(0, 1 - Math.abs(x - 800) / 900) * Math.min(1, i / 14);
    const [width, height] = STEMS[kind];
    stems.push({
      number: i + 1, kind: kind + 1, width, height, x,
      y: Math.round(408 - 210 * depth + ((i * 37) % 23)),
      angle: Math.round(180 - side * 34 + ((i * 29) % 45) - 22),
      scale: Math.round((0.46 + ((i * 3) % 7) / 90) * 100) / 100,
    });
  }
  return stems.sort((a, b) => b.y - a.y);
}

templates.addGlobal("laid_stems", laidStems);

// Equirectangular projection the region outlines in src/data/regions.json were drawn with.
const MAP_WIDTH = 1000;
const MAP_HEIGHT = 664;
const mapPoint = (lat, lon) => [
  Math.round((lon - 55.9758) * 0.750111 * 74.52543 + 20), Math.round((45.558719 - lat) * 74.52543 + 20)];

// Everything a public handler needs: database, language and rendering.
function page(c) {
  const slug = c.req.param("lang");
  if (!Object.hasOwn(SLUGS, slug)) throw notFound();
  const { db, settings, limiter } = c.env;
  const t = translator(db, SLUGS[slug]);
  const client = visitorKey(c.req.header("cf-connecting-ip") ?? "");
  return {
    c, db, t, settings, client,
    url: (path) => `/${t.slug}${path}`,
    allow: (bucket, limit, seconds = 3600) => limiter.allow(bucket, client, limit, seconds),
    person(personId) {
      const row = people.published(db, personId);
      if (!row) throw notFound();
      return row;
    },
    categories: () => db.all("SELECT * FROM categories WHERE active ORDER BY sort, id"),
    regions: () => db.all("SELECT * FROM regions ORDER BY sort, id"),
    render(template, context = {}, status = 200) {
      const url = new URL(c.req.url);
      // A rejected message re-renders the person page under the address of the POST.
      const rest = url.pathname.split("/").slice(2).join("/").replace(/\/message$/, "");
      if (getCookie(c, "lang") !== t.slug) {
        setCookie(c, "lang", t.slug, {
          path: "/", maxAge: 31536000, sameSite: "Lax", httpOnly: true, secure: settings.cookieSecure });
      }
      return html(c, template + ".njk", {
        t, rest, query: url.search.slice(1), flash: url.searchParams.get("done"), section: template,
        request: requestView(c), ...context,
      }, status);
    },
  };
}

export const router = new Hono();

router.get("/", (c) => {
  const slug = preferredSlug(getCookie(c, "lang"), c.req.header("accept-language"), c.var.language);
  c.header("Vary", "Accept-Language, Cookie");
  c.header("Cache-Control", "no-cache");
  return c.redirect(`/${slug}`, 302);
});

const PHOTOS = " FROM photos ph JOIN people p ON p.id = ph.person_id JOIN categories c ON c.id = p.category_id" +
  " WHERE p.verification = 'published' AND NOT ph.hidden AND (ph.free OR ?)";
const PHOTOS_PER_PAGE = 96;

router.get("/photo/:size/:file{[0-9]+\\.webp}", (c) => {
  const { db, settings } = c.env;
  const size = c.req.param("size");
  if (!["small", "medium", "large"].includes(size)) throw notFound();
  const row = db.get("SELECT ph.file" + PHOTOS + " AND ph.id = ?",
    Number(settings.showUncleared), Number(c.req.param("file").slice(0, -5)));
  if (!row) throw notFound();
  // Private: a shared cache would go on serving a photograph that was taken down.
  return fileResponse(c, `photos/${row.file}-${size}.webp`, { headers: { "Cache-Control": "private, max-age=86400" } });
});

const QUOTES = "SELECT q.*, p.name AS portrait_name, p.credit, p.license, p.license_url, p.source_url AS portrait_url" +
  " FROM quotes q LEFT JOIN portraits p ON p.id = q.portrait_id AND p.active WHERE q.active AND q.lang = ?" +
  " ORDER BY q.date DESC, q.id";

// Quotes with their portraits, a different one first each day. Uzbek quotes are shown exactly as
// published, in either script, never converted.
function quotesFor({ db, t }) {
  let rows = db.all(QUOTES, t.lang);
  if (!rows.length && UZBEK.includes(t.lang)) rows = db.all(QUOTES, "uz_latn");
  const first = rows.length ? dayNumber() % rows.length : 0;
  return [...rows.slice(first), ...rows.slice(0, first)];
}

const peopleSql = (extra = "") =>
  `SELECT p.*, c.name AS category_name, r.name AS region_name${extra} FROM people p` +
  " JOIN categories c ON c.id = p.category_id LEFT JOIN regions r ON r.id = p.region_id WHERE p.verification = 'published'";
const STORIES = " FROM messages m JOIN people p ON p.id = m.person_id WHERE m.status = 'published' AND p.verification = 'published'";
const THANKS = " FROM messages WHERE person_id IS NULL AND status = 'published'";

// Remembrance dates from today onwards, wrapping around the year.
const nearestDates = (db, limit = 4) =>
  db.all(peopleSql(", substr(p.death, 6) AS day") + " AND length(p.death) = 10" +
    " ORDER BY substr(p.death, 6) < ?, substr(p.death, 6), p.death LIMIT ?", today().slice(5), limit);

function mapData(db) {
  const regions = db.all("SELECT r.*, (SELECT count(*) FROM people p WHERE p.region_id = r.id AND p.verification = 'published') AS n" +
    " FROM regions r ORDER BY r.sort, r.id");
  const memorials = db.all("SELECT m.*, r.name AS region_name FROM memorials m LEFT JOIN regions r ON r.id = m.region_id" +
    " WHERE m.active ORDER BY r.sort, m.id");
  const most = Math.max(0, ...regions.map((r) => r.n)) || 1;
  const shapes = regions.filter((r) => r.map_path).map((r) => [r, r.n ? Math.max(1, Math.round((4 * r.n) / most)) : 0]);
  const points = memorials.filter((m) => m.lat !== null && m.lon !== null)
    .map((m) => [m.id, ...mapPoint(m.lat, m.lon)])
    .filter(([, x, y]) => x >= 0 && x <= MAP_WIDTH && y >= 0 && y <= MAP_HEIGHT);
  return { regions, shapes, memorials, points };
}

router.get("/:lang", (c) => {
  const p = page(c);
  const { db } = p;
  const categories = db.all("SELECT c.*, (SELECT count(*) FROM people p WHERE p.category_id = c.id AND p.verification = 'published') AS n" +
    " FROM categories c WHERE c.active ORDER BY c.sort, c.id");
  const total = db.value("SELECT count(*) FROM people WHERE verification = 'published'");
  const { shapes, points } = mapData(db);
  const [year, month, day] = today().split("-").map(Number);
  return p.render("home", {
    categories, quotes: quotesFor(p), total, flowers: db.value("SELECT coalesce(sum(n), 0) FROM common_flowers"),
    names: db.all("SELECT id, name, birth, death, status FROM people WHERE verification = 'published'" +
      " ORDER BY id * ? % 7919, id LIMIT ?", (dayNumber() % 7918) + 1, NAMES_ON_THE_WALL),
    dates: nearestDates(db).map((row) => ({ ...row, dd: row.day.split("-").map(Number) })),
    now: { year, month, day },
    thanks: db.all("SELECT *" + THANKS + " ORDER BY id DESC LIMIT 2"),
    stories: db.all("SELECT m.*, p.name" + STORIES + " ORDER BY m.id DESC LIMIT 2"),
    shapes, points, width: MAP_WIDTH, height: MAP_HEIGHT,
  });
});

const query = (object) => new URLSearchParams(object).toString();
const only = (object) => Object.fromEntries(Object.entries(object).filter(([, v]) => v));

router.get("/:lang/people", (c) => {
  const p = page(c);
  const { db, t } = p;
  const arg = (name) => c.req.query(name) ?? "";
  const q = arg("q").trim().slice(0, 100);
  const rank = arg("rank").trim().slice(0, 100);
  const categories = p.categories();
  const regions = p.regions();
  const medals = people.counted(db, "medals").filter((m) => m.n);
  const chosen = Object.fromEntries([["category", categories], ["region", regions], ["medal", medals]]
    .map(([name, rows]) => [name, rows.find((r) => r.slug === arg(name)) ?? null]));
  const status = people.STATUSES.includes(arg("status")) ? arg("status") : "";
  const years = { year: people.yearRange(arg("year")), birth: people.yearRange(arg("birth")) };
  const sort = Object.hasOwn(people.SORTS, arg("sort")) ? arg("sort") : "surname";
  const view = arg("view");
  const number = Math.max(1, toInt(arg("p")) || 1);
  const [rows, total] = people.query(db, {
    page: number, sort, lang: t.lang, q, status, ...years,
    ranks: rank ? people.matchingRanks(db, rank) : null,
    ...Object.fromEntries(Object.entries(chosen).map(([name, row]) => [name, row?.id ?? null])),
  });
  const filters = only({
    q, status, rank,
    ...Object.fromEntries(Object.entries(chosen).map(([k, row]) => [k, row?.slug])),
    ...Object.fromEntries(Object.entries(years).map(([k, v]) => [k, v && [...new Set(v)].join("-")])),
  });
  const shape = {};
  if (sort !== "surname") shape.sort = sort;
  if (view === "table") shape.view = view;
  const medalsOf = {};
  if (shape.view && rows.length) {
    for (const { person_id, name } of db.all(
      "SELECT x.person_id, m.name FROM person_medals x JOIN medals m ON m.id = x.medal_id" +
      ` WHERE x.person_id IN (${marks(rows)}) ORDER BY m.sort`, ...rows.map((r) => r.id))) {
      (medalsOf[person_id] ??= []).push(name);
    }
  }
  const category = chosen.category;
  return p.render("people", {
    people: rows, total, page_number: number, pages: Math.max(1, Math.ceil(total / people.PAGE_SIZE)),
    filters, shape, sort, has_filters: Object.keys(filters).length > 0,
    narrowed: Object.keys(filters).some((k) => k !== "q" && (filters.q || k !== "category")),
    shape_query: query(shape), base_query: query({ ...filters, ...shape }), medals_of: medalsOf, medals,
    // The same search with something changed; keyword arguments arrive as one object.
    address: ({ __keywords, ...change }) => "?" + query(only({ ...filters, ...shape, ...change })),
    ranks: [...new Set(people.ranks(db).map((r) => t.content(r)?.text ?? ""))],
    categories, regions, category,
  });
});

const photoFilter = (p, category) => {
  const args = [Number(p.settings.showUncleared)];
  return category ? [PHOTOS + " AND c.slug = ?", [...args, category]] : [PHOTOS, args];
};

router.get("/:lang/photos", (c) => {
  const p = page(c);
  const number = Math.max(1, toInt(c.req.query("p")) || 1);
  const [everything, allArgs] = photoFilter(p, "");
  const categories = p.db.all(`SELECT c.slug, c.name, count(*) AS n${everything} GROUP BY c.id ORDER BY c.sort, c.id`, ...allArgs);
  let category = c.req.query("category") ?? "";
  if (!categories.some((x) => x.slug === category)) category = "";
  const [chosen, args] = photoFilter(p, category);
  const total = p.db.value("SELECT count(*)" + chosen, ...args);
  const rows = p.db.all(`SELECT p.id, p.name, p.status, p.death, ph.id AS photo_id${chosen}` +
    ` ORDER BY ${people.order("surname", p.t.lang)} LIMIT ? OFFSET ?`, ...args, PHOTOS_PER_PAGE, (number - 1) * PHOTOS_PER_PAGE);
  return p.render("photos", {
    people: rows, total, everyone: categories.reduce((n, x) => n + x.n, 0), categories, category,
    page_number: number, pages: Math.max(1, Math.ceil(total / PHOTOS_PER_PAGE)),
    base_query: category ? query({ category }) : "",
  });
});

// Everyone on the wall as [person, photograph, name], for the zoomable grid. A fourth value of 1
// marks a veteran who may be living and is shown without the mourning ribbon.
router.get("/:lang/photos.json", (c) => {
  const p = page(c);
  const [chosen, args] = photoFilter(p, c.req.query("category") ?? "");
  const rows = p.db.all("SELECT p.id, ph.id AS photo_id, p.name, p.status = 'veteran' AND COALESCE(p.death, '') = '' AS living" +
    `${chosen} ORDER BY ${people.order("surname", p.t.lang)}`, ...args);
  return c.json(rows.map((r) => [r.id, r.photo_id, p.t.name(r.name), ...(r.living ? [1] : [])]));
});

router.get("/:lang/photos/:person", (c) => {
  const p = page(c);
  const row = p.person(id(c, "person"));
  if (!isPublic(row, p.settings)) throw notFound();
  return p.render("photo_card", { p: row });
});

function renderPerson(p, row, errors = {}, values = {}) {
  const { db, t } = p;
  const history = db.all("SELECT * FROM history WHERE person_id = ? AND public ORDER BY id DESC", row.id)
    .map((h) => ({
      date: h.created_at.slice(0, 10), action: h.action, note: h.note,
      fields: Object.keys(JSON.parse(h.fields)).filter((f) => !f.startsWith("legal")).map((f) => t("field." + f)).join(", "),
    }))
    .filter((h) => h.action !== "updated" || h.fields);
  return p.render("person", {
    p: row, has_photo: isPublic(row, p.settings), sources: JSON.parse(row.sources),
    medals: people.medalsOf(db, row.id), memorials: people.memorialsOf(db, row.id),
    documents: people.documentsOf(db, row.id),
    others: db.all(peopleSql() + " AND p.category_id = ? AND p.id <> ? ORDER BY p.id > ?, p.id DESC LIMIT 12",
      row.category_id, row.id, row.id),
    messages: db.all("SELECT * FROM messages WHERE person_id = ? AND status = 'published' ORDER BY id DESC LIMIT 200", row.id),
    history, errors, values,
  }, Object.keys(errors).length ? 422 : 200);
}

router.get("/:lang/person/:person", (c) => {
  const p = page(c);
  return renderPerson(p, p.person(id(c, "person")));
});

function acceptFlower(p, personId, back) {
  let done = "flower_limit";
  if (p.allow("flower", 60)) {
    const visitor = p.client + "\n" + (p.c.req.header("user-agent") ?? "");
    done = layFlower(p.db, personId, visitor) ? "flower" : "flower_already";
  }
  return p.c.redirect(p.url(`${back}?done=${done}#flowers`), 303);
}

router.post("/:lang/person/:person/flower", (c) => {
  const p = page(c);
  const personId = id(c, "person");
  p.person(personId);
  return acceptFlower(p, personId, `/person/${personId}`);
});

router.post("/:lang/flower", (c) => acceptFlower(page(c), null, ""));

router.get("/:lang/portrait/:portrait", (c) => {
  const p = page(c);
  const row = p.db.get("SELECT filename FROM portraits WHERE id = ? AND active", id(c, "portrait"));
  if (!row) throw notFound();
  return fileResponse(c, "documents/" + row.filename, { headers: { "Cache-Control": "public, max-age=3600" } });
});

export const documentResponse = (c, row) =>
  fileResponse(c, "documents/" + row.filename, { type: row.mime, filename: row.filename });

router.get("/:lang/document/:document", (c) => {
  const p = page(c);
  const row = p.db.get("SELECT d.* FROM documents d JOIN people p ON p.id = d.person_id WHERE d.id = ?" +
    " AND d.published AND p.verification = 'published'", id(c, "document"));
  if (!row) throw notFound();
  return documentResponse(c, row);
});

function checkLengths(t, values, limits, required) {
  const errors = {};
  for (const f of required) if (!values[f]) errors[f] = t("error.required");
  for (const [f, n] of Object.entries(limits)) if (values[f].length > n) errors[f] = t("error.long", { n });
  return errors;
}

const fields = (form, names) => Object.fromEntries(names.map((f) => [f, textField(form, f)]));

// Checks shared by every public form. A filled trap field means a robot: it is thanked and ignored.
function accept(p, form, errors, bucket, showErrors, success, write) {
  if (!form.get("consent")) errors.consent = p.t("error.consent");
  const trapped = Boolean(form.get("website"));
  if (!Object.keys(errors).length && !trapped && !p.allow(bucket, 5)) errors.form = p.t("error.limit");
  if (Object.keys(errors).length) return showErrors();
  if (!trapped) write();
  return p.c.redirect(p.url(success), 303);
}

function acceptMessage(p, form, personId, showErrors, success) {
  const values = fields(form, ["author", "relation", "text"]);
  const errors = checkLengths(p.t, values, { author: 100, relation: 100, text: 3000 }, ["author", "text"]);
  return accept(p, form, errors, "message", () => showErrors(errors, values), success, () =>
    p.db.run("INSERT INTO messages (person_id, author, relation, text, lang, consent_text) VALUES (?,?,?,?,?,?)",
      personId, values.author, values.relation, values.text, p.t.lang, p.t("messages.consent")));
}

router.post("/:lang/person/:person/message", async (c) => {
  const form = await readForm(c, PUBLIC_BODY_LIMIT);
  const p = page(c);
  const personId = id(c, "person");
  const row = p.person(personId);
  return acceptMessage(p, form, personId, (errors, values) => renderPerson(p, row, errors, values),
    `/person/${personId}?done=message#messages`);
});

function renderThanks(p, errors = {}, values = {}, number = 1) {
  const total = p.db.value("SELECT count(*)" + THANKS);
  const rows = p.db.all("SELECT *" + THANKS + " ORDER BY id DESC LIMIT ? OFFSET ?", STORIES_PER_PAGE, (number - 1) * STORIES_PER_PAGE);
  return p.render("thanks", {
    messages: rows, page_number: number, pages: Math.max(1, Math.ceil(total / STORIES_PER_PAGE)), errors, values,
  }, Object.keys(errors).length ? 422 : 200);
}

router.get("/:lang/thanks", (c) => renderThanks(page(c), {}, {}, Math.max(1, toInt(c.req.query("p")) || 1)));

router.post("/:lang/thanks", async (c) => {
  const form = await readForm(c, PUBLIC_BODY_LIMIT);
  const p = page(c);
  return acceptMessage(p, form, null, (errors, values) => renderThanks(p, errors, values), "/thanks?done=message#messages");
});

const SUGGEST_LIMITS = {
  name: 200, birth: 10, death: 10, rank: 300, cause: 1000, story: 6000, sources: 2000, submitter: 100, contact: 200, relation: 200 };

function renderSuggest(p, errors = {}, values = {}) {
  return p.render("suggest", {
    categories: p.categories(), regions: p.regions(),
    options: (rows) => rows.map((r) => [r.id, p.t.content(r.name)?.text ?? ""]), errors, values,
  }, Object.keys(errors).length ? 422 : 200);
}

router.get("/:lang/suggest", (c) => renderSuggest(page(c)));

function acceptSuggestion(p, form, kind, personId, payload, values, errors, consentText, showErrors, success) {
  return accept(p, form, errors, "suggest", showErrors, success, () =>
    p.db.run("INSERT INTO suggestions (kind, person_id, payload, lang, submitter, contact, relation, consent_text)" +
      " VALUES (?,?,?,?,?,?,?,?)",
      kind, personId, dumps(payload), p.t.lang, values.submitter, values.contact, values.relation, consentText));
}

router.post("/:lang/suggest", async (c) => {
  const form = await readForm(c, PUBLIC_BODY_LIMIT);
  const p = page(c);
  const { t } = p;
  const values = fields(form, [...Object.keys(SUGGEST_LIMITS), "category", "region", "status"]);
  const errors = checkLengths(t, values, SUGGEST_LIMITS, ["name", "sources", "submitter", "contact", "relation"]);
  const dates = {};
  for (const f of ["birth", "death"]) {
    try {
      dates[f] = people.parseDate(values[f]);
    } catch (e) {
      if (!(e instanceof people.Invalid)) throw e;
      errors[f] = t("error.date");
    }
  }
  if ("birth" in dates && "death" in dates && !people.datesInOrder(dates.birth, dates.death)) errors.death = t("error.order");
  const category = toInt(values.category);
  if (!p.categories().some((x) => x.id === category)) errors.category = t("error.choice");
  const region = toInt(values.region);
  if (values.region && !p.regions().some((x) => x.id === region)) errors.region = t("error.choice");
  if (!people.STATUSES.includes(values.status)) errors.status = t("error.choice");
  const payload = {
    ...Object.fromEntries(["name", "status", "rank", "cause", "story", "sources"].map((f) => [f, values[f]])),
    ...dates, category_id: category, region_id: region,
  };
  return acceptSuggestion(p, form, "person", null, payload, values, errors, t("form.consent"),
    () => renderSuggest(p, errors, values), "/suggest?done=suggest");
});

const renderCorrect = (p, row, errors = {}, values = {}) =>
  p.render("correct", { p: row, errors, values }, Object.keys(errors).length ? 422 : 200);

router.get("/:lang/person/:person/correct", (c) => {
  const p = page(c);
  return renderCorrect(p, p.person(id(c, "person")));
});

router.post("/:lang/person/:person/correct", async (c) => {
  const form = await readForm(c, PUBLIC_BODY_LIMIT);
  const p = page(c);
  const personId = id(c, "person");
  const row = p.person(personId);
  const { t } = p;
  const limits = { text: 6000, sources: 2000, submitter: 100, contact: 200, relation: 200 };
  const values = fields(form, [...Object.keys(limits), "kind"]);
  const errors = checkLengths(t, values, limits, ["text", "submitter", "contact", "relation"]);
  if (!["correction", "removal"].includes(values.kind)) errors.kind = t("error.choice");
  return acceptSuggestion(p, form, values.kind, personId, { text: values.text, sources: values.sources }, values, errors,
    t("correct.consent"), () => renderCorrect(p, row, errors, values), `/person/${personId}/correct?done=suggest`);
});

router.get("/:lang/calendar", (c) => {
  const p = page(c);
  const [year, nowMonth, nowDay] = today().split("-").map(Number);
  const month = toInt(c.req.query("month"));
  const m = month || nowMonth;
  const d = toInt(c.req.query("day")) || (month ? 1 : nowDay);
  const length = (y, mm) => new Date(Date.UTC(y, mm, 0)).getUTCDate();
  // A leap year, so that 29 February exists.
  if (!(m >= 1 && m <= 12 && d >= 1 && d <= length(2024, m))) throw notFound();
  const two = (n) => String(n).padStart(2, "0");
  const key = `${two(m)}-${two(d)}`;
  const rows = p.db.all(peopleSql(", substr(p.death, 6) = ?1 AS died") +
    " AND (substr(p.death, 6) = ?1 OR substr(p.birth, 6) = ?1) ORDER BY died DESC, p.death", key);
  const marked = p.db.all("SELECT substr(death, 9) AS d FROM people WHERE verification = 'published' AND length(death) = 10" +
    " AND substr(death, 6, 2) = ?1 UNION SELECT substr(birth, 9) FROM people WHERE verification = 'published'" +
    " AND length(birth) = 10 AND substr(birth, 6, 2) = ?1", two(m)).map((r) => Number(r.d));
  // The grid uses the current year's weekdays, Monday first.
  const first = (new Date(Date.UTC(year, m - 1, 1)).getUTCDay() + 6) % 7;
  return p.render("calendar", {
    people: rows, month: m, day: d, first, marked, is_today: m === nowMonth && d === nowDay,
    days: m === 2 ? 29 : length(year, m),
  });
});

router.get("/:lang/map", (c) => {
  const p = page(c);
  return p.render("map", { ...mapData(p.db), width: MAP_WIDTH, height: MAP_HEIGHT });
});

router.get("/:lang/stories", (c) => {
  const p = page(c);
  const number = Math.max(1, toInt(c.req.query("p")) || 1);
  const total = p.db.value("SELECT count(*)" + STORIES);
  const rows = p.db.all("SELECT m.*, p.name" + STORIES + " ORDER BY m.id DESC LIMIT ? OFFSET ?",
    STORIES_PER_PAGE, (number - 1) * STORIES_PER_PAGE);
  return p.render("stories", {
    messages: rows, page_number: number, pages: Math.max(1, Math.ceil(total / STORIES_PER_PAGE)), base_query: "" });
});

router.get("/:lang/stats", (c) => {
  const p = page(c);
  return p.render("stats", people.statistics(p.db));
});

router.get("/:lang/about", (c) => page(c).render("text", { key: "about" }));
router.get("/:lang/privacy", (c) => page(c).render("text", { key: "privacy" }));

// Read-only open API for researchers: /api/v1, its OpenAPI schema and the page that renders it.
// Only published records and only what the public pages show. Every field is listed by name, so a
// new database column never appears here by itself.
import { Hono } from "hono";
import openapi from "../data/openapi.json";
import { apiTitle, DOCS_HOSTS } from "../domains.js";
import { html } from "../http.js";
import { SLUG_OF } from "../i18n.js";
import * as people from "../people.js";
import { visitorKey } from "../security.js";

const REQUESTS_PER_MINUTE = 120;
const PAGE_SIZE = 50;
const MAX_PAGE_SIZE = 100;

const error = (c, status, detail, headers) => c.json({ detail }, status, headers);

// Address of the public pages, in the language of this domain (also when asked on a docs host).
function pageUrl(c) {
  const url = new URL(c.req.url);
  const host = DOCS_HOSTS.has(url.hostname) ? url.host.slice(url.host.indexOf(".") + 1) : url.host;
  return `${url.protocol}//${host}/${c.var.language || SLUG_OF.uz_latn}`;
}

const json = JSON.parse;
// Every language is listed, null where the text was not entered.
const texts = (stored) => ({ ru: null, en: null, uz_latn: null, uz_cyrl: null, uz_new: null, ...json(stored) });

function summary(row, url) {
  const site = url.slice(0, url.lastIndexOf("/"));
  return {
    id: row.id, name: texts(row.name), rank: texts(row.rank), unit: texts(row.unit),
    birth: row.birth, death: row.death, status: row.status,
    category: { slug: row.category_slug, name: texts(row.category_name) },
    region: row.region_slug ? { slug: row.region_slug, name: texts(row.region_name) } : null,
    photo: row.photo_free
      ? { url: `${site}/photo/large/${row.photo_id}.webp`, license: row.photo_license, credit: row.photo_credit, source_url: row.photo_source }
      : null,
    url: `${url}/person/${row.id}`,
  };
}

const named = (rows) => rows.map((r) => ({ slug: r.slug, name: texts(r.name), people: r.n }));

export const router = new Hono();

router.use("/v1/*", async (c, next) => {
  const client = visitorKey(c.req.header("cf-connecting-ip") ?? "");
  if (!c.env.limiter.allow("api", client, REQUESTS_PER_MINUTE, 60)) {
    return error(c, 429, "Too many requests, try again in a minute", { "Retry-After": "60" });
  }
  await next();
});

router.get("/v1/people", (c) => {
  const { db } = c.env;
  const problems = [];
  const bad = (name, msg) => problems.push({ loc: ["query", name], msg });
  const text = (name) => {
    const value = c.req.query(name) ?? "";
    if (value.length > 100) bad(name, "String should have at most 100 characters");
    return value;
  };
  const number = (name, fallback, min, max) => {
    const value = c.req.query(name);
    if (value === undefined) return fallback;
    const n = Number(value);
    if (!/^-?\d+$/.test(value) || n < min || n > max) bad(name, `Input should be an integer from ${min} to ${max}`);
    return n;
  };
  const q = text("q");
  const slugs = [["category", "categories", text("category")], ["region", "regions", text("region")], ["medal", "medals", text("medal")]];
  const status = c.req.query("status") ?? "";
  if (c.req.query("status") !== undefined && !people.STATUSES.includes(status)) bad("status", "Input should be 'fallen' or 'veteran'");
  const year = number("year", null, 1800, 2999);
  const page = number("page", 1, 1, 1_000_000);
  const perPage = number("per_page", PAGE_SIZE, 1, MAX_PAGE_SIZE);
  if (problems.length) return error(c, 422, problems);

  const ids = {};
  let unknown = false;
  for (const [name, table, slug] of slugs) {
    if (!slug) continue;
    ids[name] = db.value(`SELECT id FROM ${table} WHERE slug = ?`, slug);
    unknown ||= !ids[name];
  }
  const [rows, total] = unknown ? [[], 0] : people.query(db, {
    page, size: perPage, q: q.trim(), status, year: year && [String(year), String(year)], ...ids });
  const url = pageUrl(c);
  return c.json({ total, page, per_page: perPage, pages: Math.ceil(total / perPage), items: rows.map((r) => summary(r, url)) });
});

router.get("/v1/people/:id", (c) => {
  const { db } = c.env;
  const text = c.req.param("id");
  if (!/^\d{1,15}$/.test(text) || Number(text) < 1) return error(c, 422, [{ loc: ["path", "person_id"], msg: "Input should be a positive integer" }]);
  const personId = Number(text);
  const row = people.published(db, personId);
  if (!row) return error(c, 404, "Not found");
  const url = pageUrl(c);
  return c.json({
    ...summary(row, url),
    cause: texts(row.cause), biography: texts(row.bio), flowers: row.flowers,
    medals: people.medalsOf(db, personId).map((m) => ({ slug: m.slug, name: texts(m.name) })),
    memorials: people.memorialsOf(db, personId).map((m) => ({
      name: texts(m.name), description: texts(m.description), latitude: m.lat, longitude: m.lon, source_url: m.source_url })),
    sources: json(row.sources),
    documents: people.documentsOf(db, personId).map((d) => ({
      title: texts(d.title), rights_note: d.rights_note, url: `${url}/document/${d.id}` })),
  });
});

router.get("/v1/categories", (c) => {
  const rows = people.counted(c.env.db, "categories", "active");
  return c.json(named(rows).map((x, i) => ({ ...x, description: texts(rows[i].description) })));
});
router.get("/v1/regions", (c) => c.json(named(people.counted(c.env.db, "regions"))));
router.get("/v1/medals", (c) => c.json(named(people.counted(c.env.db, "medals"))));

router.get("/v1/statistics", (c) => {
  const s = people.statistics(c.env.db);
  return c.json({
    total: s.total, fallen: s.statuses.fallen ?? 0, veterans: s.statuses.veteran ?? 0,
    by_category: named(s.by_category), by_region: named(s.by_region), without_region: s.no_region,
    by_death_year: s.years.map((y) => ({ year: y.year, people: y.n })), without_death_year: s.no_year,
  });
});

router.get("/openapi.json", (c) =>
  c.json({ ...openapi, info: { ...openapi.info, title: apiTitle(new URL(c.req.url).hostname) } }));

// Swagger UI, served from our own static files.
router.get("/docs", (c) => html(c, "api_docs.njk", { title: apiTitle(new URL(c.req.url).hostname) }));

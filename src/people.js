// Reading and changing people records. Every change goes through save() or setVerification(),
// which keep the search key and the correction history right.
import { dumps, marks } from "./db.js";
import { UZBEK, fold, hasCyrillic, personName, searchKey, sortKeys, splitWords } from "./translit.js";
import { photoFiles, PHOTO_COLUMNS } from "./photos.js";

export const LOCALIZED = ["name", "rank", "unit", "cause", "bio"];
export const PLAIN = ["birth", "death", "status", "category_id", "region_id", "sources", "legal_basis", "legal_note"];
export const FIELDS = [...LOCALIZED, ...PLAIN];
export const STATUSES = ["fallen", "veteran"];
export const VERIFICATION = ["draft", "verified", "published"];
export const LEGAL_BASES = ["", "heirs_consent", "own_consent", "official_publication"];
export const PAGE_SIZE = 48;

export class Invalid extends Error {}

// Accept YYYY, YYYY-MM, YYYY-MM-DD and DD.MM.YYYY, MM.YYYY; throw Invalid otherwise.
export function parseDate(input) {
  let value = input.trim();
  if (!value) return null;
  if (value.includes(".")) value = value.split(".").reverse().join("-");
  if (!/^\d{4}(-\d{2}(-\d{2})?)?$/.test(value)) throw new Invalid(value);
  const [year, month = 1, day = 1] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (year < 1800 || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day || date > Date.now()) {
    throw new Invalid(value);
  }
  return value;
}

// Compare only the precision both dates share.
export function datesInOrder(birth, death) {
  if (!birth || !death) return true;
  const size = Math.min(birth.length, death.length);
  return birth.slice(0, size) <= death.slice(0, size);
}

// One source per line: 'title | https://...', a bare title or a bare address.
export function parseSources(text) {
  const sources = [];
  for (const line of text.split(/\r\n|\r|\n/)) {
    const bar = line.lastIndexOf("|");
    let title = bar < 0 ? "" : line.slice(0, bar).trim();
    let url = line.slice(bar + 1).trim();
    if (!title) [title, url] = [url, ""];
    if (/^https?:\/\//.test(title) && !url) url = title;
    if (url && !/^https?:\/\/[^\s/]+/.test(url)) throw new Invalid(url);
    if (title) sources.push({ title, url });
  }
  return sources;
}

export const formatSources = (stored) =>
  JSON.parse(stored).map((s) => (s.url === "" || s.url === s.title ? s.title : `${s.title} | ${s.url}`)).join("\n");

const links = (db, table, column, personId) =>
  db.all(`SELECT ${column} AS id FROM ${table} WHERE person_id = ? ORDER BY 1`, personId).map((r) => r.id);
export const medalIds = (db, personId) => links(db, "person_medals", "medal_id", personId);
export const memorialIds = (db, personId) => links(db, "person_memorials", "memorial_id", personId);

function setLinks(db, table, column, personId, ids) {
  db.run(`DELETE FROM ${table} WHERE person_id = ?`, personId);
  for (const id of new Set(ids)) db.run(`INSERT INTO ${table} (person_id, ${column}) VALUES (?, ?)`, personId, id);
}

export function record(db, personId, action, { fields = {}, note = "", isPublic = false } = {}) {
  db.run("INSERT INTO history (person_id, action, fields, note, public) VALUES (?,?,?,?,?)",
    personId, action, dumps(fields), note, Number(isPublic));
}

// Insert or update. `data` has every key of FIELDS: localised ones as objects, sources as a list.
// New people are always drafts.
export function save(db, data, personId = null, { medals = [], memorials = [], note = "", action = "created" } = {}) {
  const row = {};
  for (const f of FIELDS) row[f] = LOCALIZED.includes(f) || f === "sources" ? dumps(data[f]) : data[f];
  row.search = searchKey(data.name);
  Object.assign(row, sortKeys(data.name));
  const columns = Object.keys(row);
  if (personId === null) {
    const { id } = db.run(`INSERT INTO people (${columns.join(", ")}) VALUES (${marks(columns)})`, ...Object.values(row));
    setLinks(db, "person_medals", "medal_id", id, medals);
    setLinks(db, "person_memorials", "memorial_id", id, memorials);
    record(db, id, action, { note });
    return id;
  }

  const old = db.get("SELECT * FROM people WHERE id = ?", personId);
  const changes = {};
  for (const f of FIELDS) if (old[f] !== row[f]) changes[f] = [old[f], row[f]];
  for (const [field, before, after] of [
    ["medals", medalIds(db, personId), [...new Set(medals)].sort((a, b) => a - b)],
    ["memorials", memorialIds(db, personId), [...new Set(memorials)].sort((a, b) => a - b)],
  ]) {
    if (dumps(before) !== dumps(after)) changes[field] = [before, after];
  }
  if (!Object.keys(changes).length) return personId;
  db.run(`UPDATE people SET ${columns.map((c) => `${c} = ?`).join(", ")}, updated_at = CURRENT_TIMESTAMP WHERE id = ?`,
    ...Object.values(row), personId);
  setLinks(db, "person_medals", "medal_id", personId, medals);
  setLinks(db, "person_memorials", "memorial_id", personId, memorials);
  record(db, personId, "updated", { fields: changes, note, isPublic: old.verification === "published" });
  return personId;
}

// Why a record may not be verified or published yet (messages for the admin).
export function publishProblems(db, personId) {
  const p = db.get("SELECT p.*, c.sensitive FROM people p JOIN categories c ON c.id = p.category_id WHERE p.id = ?", personId);
  const problems = [];
  if (!JSON.parse(p.sources).length) problems.push("Нужен хотя бы один источник.");
  const hasCause = Object.values(JSON.parse(p.cause)).some(Boolean);
  if ((hasCause || p.sensitive || p.status === "veteran") && !(p.legal_basis && p.legal_note)) {
    const why = hasCause ? "указана причина гибели"
      : p.status === "veteran" ? "ветеран может быть жив"
      : "категория относится к особым персональным данным";
    problems.push(`Нужны правовое основание и пояснение к нему: ${why}.`);
  }
  return problems;
}

// Move a record between draft, verified and published; returns problems, if any.
export function setVerification(db, personId, state) {
  const old = db.value("SELECT verification FROM people WHERE id = ?", personId);
  if (state === old) return [];
  if (state !== "draft") {
    const problems = publishProblems(db, personId);
    if (problems.length) return problems;
  }
  db.run("UPDATE people SET verification = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", state, personId);
  const action = state !== "draft" ? state : old === "published" ? "unpublished" : "draft";
  record(db, personId, action, { isPublic: state === "published" });
  return [];
}

// Set the legal basis; false if there already is one and it must stay.
export function setLegal(db, personId, basis, note, replace) {
  const old = db.get("SELECT * FROM people WHERE id = ?", personId);
  if (old.legal_basis && !replace) return false;
  const changes = {};
  for (const [f, value] of [["legal_basis", basis], ["legal_note", note]]) if (old[f] !== value) changes[f] = [old[f], value];
  if (Object.keys(changes).length) {
    db.run("UPDATE people SET legal_basis = ?, legal_note = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", basis, note, personId);
    record(db, personId, "updated", { fields: changes, isPublic: old.verification === "published" });
  }
  return true;
}

// Delete a record; returns its stored files, to be removed after the commit.
export function remove(db, personId, suggestions) {
  const files = db.all("SELECT filename FROM documents WHERE person_id = ?", personId).map((r) => "documents/" + r.filename);
  for (const { file } of db.all("SELECT file FROM photos WHERE person_id = ?", personId)) files.push(...photoFiles(file));
  if (suggestions) db.run("DELETE FROM suggestions WHERE person_id = ?", personId);
  db.run("DELETE FROM people WHERE id = ?", personId);
  return files;
}

export const findDuplicate = (db, name, birth, death) =>
  db.value("SELECT id FROM people WHERE search = ? AND birth IS ? AND death IS ?", searchKey(name), birth, death);

// WHERE clause over `people p` and its arguments. `year` of death and `birth` are [first, last] years,
// `ranks` stored values as from matchingRanks(), `legal` is missing or set.
export function conditions({ q = "", category = null, region = null, status = "", year = null, birth = null,
  medal = null, ranks = null, verification = "published", legal = "" } = {}) {
  const where = ["1"];
  const args = [];
  for (const [column, value] of [["verification", verification], ["category_id", category], ["region_id", region], ["status", status]]) {
    if (value) {
      where.push(`p.${column} = ?`);
      args.push(value);
    }
  }
  if (medal) {
    where.push("EXISTS (SELECT 1 FROM person_medals x WHERE x.person_id = p.id AND x.medal_id = ?)");
    args.push(medal);
  }
  if (legal) where.push(legal === "missing" ? "p.legal_basis = ''" : "p.legal_basis <> ''");
  for (const [column, years] of [["death", year], ["birth", birth]]) {
    if (years) {
      where.push(`substr(p.${column}, 1, 4) BETWEEN ? AND ?`);
      args.push(...years);
    }
  }
  if (ranks !== null) {
    // json_each: a statement takes at most 100 parameters.
    where.push("p.rank IN (SELECT value FROM json_each(?))");
    args.push(dumps(ranks));
  }
  if (q) {
    // Not LIKE: Cloudflare limits the length of its patterns.
    const words = splitWords(fold(q)).slice(0, 20);
    if (!words.length) where.push("0");
    for (const word of words) {
      where.push("instr(p.search, ?) > 0");
      args.push(` ${word}`);
    }
  }
  return [where.join(" AND "), args];
}

// First and last year out of "1943" or "1941-1945", null for anything else.
export function yearRange(text) {
  const match = /^(\d{4})(?:\s*[-–—]\s*(\d{4}))?$/.exec(text.trim());
  return match ? [match[1], match[2] || match[1]].sort() : null;
}

const SHORT_RANKS = { ml: "mladshiy", st: "starshiy", gv: "gvardii" };
const rankWords = (text) => splitWords(fold(text)).map((w) => SHORT_RANKS[w] ?? w);

// Stored ranks of published people, the most frequent first.
export const ranks = (db) =>
  db.all("SELECT rank FROM people WHERE verification = 'published' AND rank <> '{}' GROUP BY rank ORDER BY count(*) DESC, rank")
    .map((r) => r.rank);

// Stored ranks with every word of `text`, in any alphabet and with usual abbreviations.
export function matchingRanks(db, text) {
  const wanted = rankWords(text);
  if (!wanted.length) return [];
  return ranks(db).filter((stored) =>
    Object.values(JSON.parse(stored)).map(rankWords).some((words) => wanted.every((q) => words.some((w) => w.startsWith(q)))));
}

export const SORTS = {
  surname: ["surname", "given", "patronymic"],
  first: ["given", "surname", "patronymic"],
  patronymic: ["patronymic", "surname", "given"],
};

// ORDER BY over `people p` in the alphabet of the language; an unknown part comes last.
export function order(sort = "surname", lang = "uz_latn") {
  const suffix = lang === "ru" || lang === "uz_cyrl" ? "_ru" : "";
  const [first, ...others] = SORTS[sort].map((part) => `p.${part}${suffix}`);
  return [`${first} = ''`, first, ...others, "p.id"].join(", ");
}

const DETAILED =
  "SELECT p.*, c.name AS category_name, c.slug AS category_slug, r.name AS region_name, r.slug AS region_slug, " +
  PHOTO_COLUMNS + " FROM people p JOIN categories c ON c.id = p.category_id" +
  " LEFT JOIN regions r ON r.id = p.region_id LEFT JOIN photos ph ON ph.person_id = p.id AND NOT ph.hidden";

// One page of people and the total number of matches; `filters` as in conditions().
export function query(db, { page = 1, size = PAGE_SIZE, sort = "surname", lang = "uz_latn", ...filters } = {}) {
  const [condition, args] = conditions(filters);
  const total = db.value(`SELECT count(*) FROM people p WHERE ${condition}`, ...args);
  const rows = db.all(`${DETAILED} WHERE ${condition} ORDER BY ${order(sort, lang)} LIMIT ? OFFSET ?`,
    ...args, size, (page - 1) * size);
  return [rows, total];
}

export const published = (db, personId) => db.get(`${DETAILED} WHERE p.id = ? AND p.verification = 'published'`, personId);

export const medalsOf = (db, personId) =>
  db.all("SELECT m.slug, m.name FROM medals m JOIN person_medals x ON x.medal_id = m.id WHERE x.person_id = ? ORDER BY m.sort", personId);
export const memorialsOf = (db, personId) =>
  db.all("SELECT m.* FROM memorials m JOIN person_memorials x ON x.memorial_id = m.id WHERE x.person_id = ? AND m.active ORDER BY m.id", personId);
export const documentsOf = (db, personId) =>
  db.all("SELECT * FROM documents WHERE person_id = ? AND published ORDER BY id", personId);

const COUNT_JOINS = {
  categories: ["people p ON p.category_id = g.id"],
  regions: ["people p ON p.region_id = g.id"],
  medals: ["(person_medals x JOIN people p ON p.id = x.person_id) ON x.medal_id = g.id"],
};

// Categories, regions or medals, each with its number `n` of published people.
export const counted = (db, table, where = "1", orderBy = "g.sort, g.id") =>
  db.all(`SELECT g.*, count(p.id) AS n FROM ${table} g LEFT JOIN ${COUNT_JOINS[table]} AND p.verification = 'published'` +
    ` WHERE ${where} GROUP BY g.id ORDER BY ${orderBy}`);

// Numbers of published people for the statistics page and the API.
export function statistics(db) {
  const totals = db.get("SELECT count(*) AS total, coalesce(sum(region_id IS NULL), 0) AS no_region," +
    " coalesce(sum(death IS NULL), 0) AS no_year FROM people WHERE verification = 'published'");
  return {
    ...totals,
    by_category: counted(db, "categories", "1", "n DESC, g.sort"),
    by_region: counted(db, "regions", "1", "n DESC, g.sort"),
    years: db.all("SELECT substr(death, 1, 4) AS year, count(*) AS n FROM people WHERE verification = 'published'" +
      " AND death IS NOT NULL GROUP BY year ORDER BY year"),
    statuses: Object.fromEntries(db.all("SELECT status, count(*) AS n FROM people WHERE verification = 'published' GROUP BY status")
      .map((r) => [r.status, r.n])),
  };
}

export const displayName = (stored) => personName(JSON.parse(stored), "ru");

// Sources typed by a visitor: never an error, an odd line stays plain text.
export function sourcesFromVisitor(text) {
  const sources = [];
  for (const line of text.split("\n").map((l) => l.trim()).filter(Boolean)) {
    try {
      sources.push(...parseSources(line));
    } catch (e) {
      if (!(e instanceof Invalid)) throw e;
      sources.push({ title: line, url: "" });
    }
  }
  return sources;
}

// Language key for text a visitor typed on the `lang` version of the site.
export function languageOf(text, lang) {
  if (hasCyrillic(text)) return UZBEK.includes(lang) || /[ЎўҚқҒғҲҳ]/.test(text) ? "uz_cyrl" : "ru";
  if (lang === "uz_new" || /[ŞşÇçĞğÖö]/.test(text)) return "uz_new";
  return lang === "en" ? "en" : "uz_latn";
}

// Data for save() out of an approved suggestion.
export function fromSuggestion(suggestion) {
  const payload = JSON.parse(suggestion.payload);
  const localized = (value) => (value ? { [languageOf(value, suggestion.lang)]: value } : {});
  return {
    name: localized(payload.name), rank: localized(payload.rank), unit: {},
    cause: localized(payload.cause), bio: localized(payload.story),
    birth: payload.birth, death: payload.death, status: payload.status,
    category_id: payload.category_id, region_id: payload.region_id,
    sources: sourcesFromVisitor(payload.sources), legal_basis: "",
    legal_note: `Заявка № ${suggestion.id} от ${suggestion.created_at.slice(0, 10)}: ` +
      `отправитель: ${suggestion.relation}. Форма принята, согласие наследников не проверено.`,
  };
}

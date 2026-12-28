// Bulk import of people from CSV. Imported people are always drafts.
import * as people from "./people.js";
import { LANGS, searchKey } from "./translit.js";

const LOCALIZED_COLUMNS = people.LOCALIZED.flatMap((f) => LANGS.map((lang) => [`${f}_${lang}`, f, lang]));
const COLUMNS = ["birth", "death", "status", "category", "region", "medals", "memorials", "sources", "legal_basis", "legal_note"];
const named = LOCALIZED_COLUMNS.map(([c]) => c);
export const HEADER = [...named.filter((c) => c.startsWith("name_")), ...COLUMNS, ...named.filter((c) => !c.startsWith("name_"))];
const MAX_ROWS = 5000;

// The file as a whole cannot be read.
export class CsvError extends Error {}

export function decode(bytes) {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes); // drops the BOM
  } catch {
    return new TextDecoder("windows-1251").decode(bytes);
  }
}

// Header line only, with a BOM so that Excel opens it as UTF-8.
export const template = () => "\ufeff" + HEADER.join(",") + "\r\n";

// Records of the file as [line number of their end, values]; empty lines are skipped.
function records(text, delimiter) {
  const out = [];
  let row = [], value = "", quoted = false, wasQuoted = false, line = 1;
  const endValue = () => {
    row.push(value);
    value = "";
    wasQuoted = false;
  };
  const endRow = () => {
    if (row.length || value || wasQuoted) {
      endValue();
      out.push([line, row]);
    }
    row = [];
  };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === "\n" || (c === "\r" && text[i + 1] !== "\n")) {
      if (quoted) value += c;
      else endRow();
      line++;
    } else if (quoted) {
      if (c !== '"') value += c;
      else if (text[i + 1] === '"') value += text[++i];
      else {
        quoted = false;
        if (![delimiter, "\r", "\n", undefined].includes(text[i + 1])) {
          throw new CsvError(`Ошибка в строке ${line}: после кавычки ожидается «${delimiter}».`);
        }
      }
    } else if (c === '"' && !value && !wasQuoted) quoted = wasQuoted = true;
    else if (c === delimiter) endValue();
    else if (c !== "\r") value += c;
  }
  if (quoted) throw new CsvError(`Ошибка в строке ${line}: не закрыта кавычка.`);
  endRow();
  return out;
}

export function parse(db, text) {
  const first = text.split("\n", 1)[0];
  const delimiter = [",", ";", "\t"].reduce((a, b) => (first.split(b).length > first.split(a).length ? b : a));
  const [head, ...body] = records(text, delimiter);
  const header = (head?.[1] ?? []).map((h) => h.trim());
  const unknown = [...new Set(header.filter((h) => !HEADER.includes(h)))].sort();
  if (unknown.length) throw new CsvError(`Неизвестные столбцы: ${unknown.join(", ")}. Возьмите заголовки из шаблона.`);
  if (!header.includes("category") || !header.some((h) => h.startsWith("name_"))) {
    throw new CsvError("Нужны столбец category и хотя бы один столбец name_….");
  }
  if (!body.length) throw new CsvError("В файле нет строк с данными.");
  if (body.length > MAX_ROWS) throw new CsvError(`В файле больше ${MAX_ROWS} строк. Разделите его на части.`);
  const lookup = {};
  for (const table of ["categories", "regions", "medals"]) {
    lookup[table] = new Map(db.all(`SELECT id, slug FROM ${table}`).map((r) => [r.slug, r.id]));
  }
  lookup.memorials = new Map(db.all("SELECT id FROM memorials").map((r) => [String(r.id), r.id]));
  const seen = new Map();
  return body.map(([line, values]) => {
    const row = { line, title: "", data: {}, medals: [], memorials: [], errors: [] };
    if (values.length > header.length) row.errors.push("лишние значения: проверьте кавычки и разделители");
    const raw = Object.fromEntries(HEADER.map((h) => [h, ""]));
    header.forEach((h, i) => (raw[h] = (values[i] ?? "").trim()));
    fill(db, row, raw, lookup, seen);
    return row;
  });
}

function fill(db, row, raw, lookup, seen) {
  const data = Object.fromEntries(people.LOCALIZED.map((f) => [f, {}]));
  for (const [column, name, lang] of LOCALIZED_COLUMNS) if (raw[column]) data[name][lang] = raw[column];
  const hasName = Object.keys(data.name).length > 0;
  if (hasName) row.title = people.displayName(JSON.stringify(data.name));
  else row.errors.push("нет имени");

  for (const f of ["birth", "death"]) {
    try {
      data[f] = people.parseDate(raw[f]);
    } catch (e) {
      if (!(e instanceof people.Invalid)) throw e;
      data[f] = null;
      row.errors.push(`${f}: неверная дата «${raw[f]}»`);
    }
  }
  if (!people.datesInOrder(data.birth, data.death)) row.errors.push("дата смерти раньше даты рождения");

  data.status = raw.status || "fallen";
  if (!people.STATUSES.includes(data.status)) row.errors.push(`status: «${raw.status}», допустимо fallen или veteran`);
  data.legal_basis = raw.legal_basis;
  data.legal_note = raw.legal_note;
  if (!people.LEGAL_BASES.includes(data.legal_basis)) {
    row.errors.push(`legal_basis: «${raw.legal_basis}», допустимо ${people.LEGAL_BASES.slice(1).join(", ")}`);
  }

  const find = (table, column, slug) => {
    if (!lookup[table].has(slug)) row.errors.push(`${column}: нет значения «${slug}» в справочнике`);
    return lookup[table].get(slug) ?? null;
  };
  const list = (column) => raw[column].split(";").map((s) => s.trim()).filter(Boolean);
  data.category_id = find("categories", "category", raw.category);
  data.region_id = raw.region ? find("regions", "region", raw.region) : null;
  row.medals = list("medals").map((s) => find("medals", "medals", s));
  row.memorials = list("memorials").map((s) => find("memorials", "memorials", s));
  try {
    data.sources = people.parseSources(raw.sources.replaceAll(";;", "\n"));
  } catch (e) {
    if (!(e instanceof people.Invalid)) throw e;
    data.sources = [];
    row.errors.push(`sources: неверный адрес «${e.message}»`);
  }

  if (hasName) {
    const key = JSON.stringify([searchKey(data.name), data.birth, data.death]);
    if (seen.has(key)) row.errors.push(`повтор строки ${seen.get(key)}`);
    else {
      const duplicate = people.findDuplicate(db, data.name, data.birth, data.death);
      if (duplicate) row.errors.push(`такой человек уже есть: запись № ${duplicate}`);
      seen.set(key, row.line);
    }
  }
  row.data = data;
}

export function store(db, rows) {
  const valid = rows.filter((r) => !r.errors.length);
  for (const r of valid) people.save(db, r.data, null, { medals: r.medals, memorials: r.memorials, action: "imported" });
  return valid.length;
}

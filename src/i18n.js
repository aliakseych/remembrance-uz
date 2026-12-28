// Interface languages, string lookup and choice of localised content.
import en from "./locales/en.json";
import ru from "./locales/ru.json";
import uz_cyrl from "./locales/uz_cyrl.json";
import uz_latn from "./locales/uz_latn.json";
import { UZBEK, oldToNew, personName, uzbekText } from "./translit.js";

// URL prefix -> language code
export const SLUGS = { uz: "uz_latn", "uz-cyrl": "uz_cyrl", "uz-new": "uz_new", ru: "ru", en: "en" };
export const SLUG_OF = Object.fromEntries(Object.entries(SLUGS).map(([slug, code]) => [code, slug]));
export const HTML_LANG = { uz_latn: "uz-Latn", uz_cyrl: "uz-Cyrl", uz_new: "uz-Latn", ru: "ru", en: "en" };
export const LABELS = { uz_latn: "Oʻzbekcha", uz_cyrl: "Ўзбекча", uz_new: "Özbekça (2026)", ru: "Русский", en: "English" };
export const DEFAULT = "uz_latn";

export const LOCALES = { ru, en, uz_latn, uz_cyrl };
let newLatin;
// Converted on first use: Workers limit the work done while starting.
Object.defineProperty(LOCALES, "uz_new", {
  enumerable: true,
  get: () => (newLatin ??= Object.fromEntries(Object.entries(uz_latn).map(([k, v]) => [k, oldToNew(v)]))),
});

// Language for a visitor who opened the bare domain: the saved choice, else the domain's, else the browser's.
export function preferredSlug(cookie, acceptLanguage, domain) {
  if (cookie && Object.hasOwn(SLUGS, cookie)) return cookie;
  if (domain) return domain;
  for (const tag of (acceptLanguage || "").toLowerCase().split(",")) {
    const code = tag.split(";")[0].trim();
    if (code.startsWith("uz-cyrl")) return "uz-cyrl";
    if (["uz", "ru", "en"].includes(code.slice(0, 2))) return code.slice(0, 2);
  }
  return SLUG_OF[DEFAULT];
}

// Localised content together with the language it is really in.
class Content {
  constructor(text, lang, foreign) {
    Object.assign(this, { text, lang, foreign });
  }

  toString() {
    return this.text;
  }
}

// A function t(key, params) with the language's other helpers as properties, as templates use it.
export function translator(db, lang) {
  let strings = LOCALES[lang];
  const langs = lang === "uz_new" ? ["uz_latn", "uz_new"] : [lang, lang];
  // Ordered so that a direct uz_new override wins over a converted uz_latn one.
  const edited = {};
  for (const { key, lang: code, value } of db.all(
    "SELECT key, lang, value FROM texts WHERE lang IN (?, ?) ORDER BY lang = 'uz_new'", ...langs)) {
    edited[key] = code !== lang ? oldToNew(value) : value;
  }
  if (Object.keys(edited).length) strings = { ...strings, ...edited };

  const t = (key, params = {}) => {
    let text = strings[key];
    if (text === undefined) throw new Error(`No text ${key}`);
    for (const [name, value] of Object.entries(params)) {
      if (name !== "__keywords") text = text.replaceAll(`{${name}}`, String(value));
    }
    return text;
  };
  const month = (number) => t("months").split("|")[number - 1];
  const monthOf = (number) => t("months.of").split("|")[number - 1];

  // Empty content is null, so that templates can test for it.
  const content = (stored) => {
    if (!stored) return null;
    const values = JSON.parse(stored);
    const text = UZBEK.includes(lang) ? uzbekText(values, lang) : values[lang];
    if (text) return new Content(text, HTML_LANG[lang], false);
    for (const code of ["ru", "uz_latn", "uz_cyrl", "uz_new", "en"]) {
      if (values[code]) return new Content(values[code], HTML_LANG[code], true);
    }
    return null;
  };

  const helpers = {
    lang,
    slug: SLUG_OF[lang],
    html_lang: HTML_LANG[lang],
    content,
    month,
    name: (stored) => personName(JSON.parse(stored), lang),
    paragraphs: (key) => t(key).split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean),
    // '1945', '1945-05' or '1945-05-09' in the visitor's language.
    date: (value) => {
      if (!value) return "";
      const [year, m, d] = value.split("-");
      if (!m) return year;
      if (!d) return t("date.month", { m: month(Number(m)), y: year });
      return t("date.full", { d: Number(d), m: monthOf(Number(m)), y: year });
    },
    day: (m, d) => t("date.day", { d, m: monthOf(m) }),
  };
  for (const [key, value] of Object.entries(helpers)) {
    Object.defineProperty(t, key, { value, configurable: true }); // `name` of a function is read-only otherwise
  }
  return t;
}

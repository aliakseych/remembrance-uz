// Conversion between Uzbek scripts, and the search key built on top of it.
//
// New Latin alphabet: Law of the Republic of Uzbekistan ZRU-1184 of 21.10.2026
// (https://lex.uz/ru/docs/8549958, in force from 22.04.2027): Oʻ -> Ö, Gʻ -> Ğ, Sh -> Ş, Ch -> Ç.

const TUTUQ = "\u02bc"; // ʼ
const TURNED = "\u02bb"; // ʻ, part of the old letters Oʻ and Gʻ
// People type these instead of ʻ and ʼ. After o/g they mean ʻ, elsewhere ʼ.
const LOOKALIKES = "'`\u2018\u2019\u00b4\u02bb";
const ANY = LOOKALIKES + TUTUQ;

const isAlpha = (c) => /\p{L}/u.test(c);
const isUpper = (s) => s !== "" && s === s.toUpperCase() && s !== s.toLowerCase();
const capitalize = (s) => s.slice(0, 1).toUpperCase() + s.slice(1);

// Web and e-mail addresses must survive a script change untouched.
// Works word by word: one pattern for whole addresses backtracks badly on long input.
function outsideAddresses(convert) {
  const word = (w) => {
    const url = /https?:\/\//.exec(w);
    if (url) return convert(w.slice(0, url.index)) + w.slice(url.index);
    const at = w.indexOf("@");
    const domain = at < 0 ? "" : w.slice(at + 1);
    return at > 0 && domain.slice(1, -1).includes(".") ? w : convert(w);
  };
  return (text) =>
    text.includes("@") || text.includes("://") ? text.split(/(\s+)/).map(word).join("") : convert(text);
}

export function normalizeOldLatin(text) {
  text = text.replace(new RegExp(`([OoGg])[${LOOKALIKES}]`, "g"), `$1${TURNED}`);
  return text.replace(new RegExp(`(?<=\\p{L})[${LOOKALIKES}](?=\\p{L})`, "gu"), (m, i) =>
    "OoGg".includes(text[i - 1]) ? m : TUTUQ);
}

const TO_NEW = {
  ["O" + TURNED]: "Ö", ["o" + TURNED]: "ö", ["G" + TURNED]: "Ğ", ["g" + TURNED]: "ğ",
  SH: "Ş", Sh: "Ş", sh: "ş", CH: "Ç", Ch: "Ç", ch: "ç",
};
const FROM_NEW = {
  Ö: "O" + TURNED, ö: "o" + TURNED, Ğ: "G" + TURNED, ğ: "g" + TURNED, Ş: "Sh", ş: "sh", Ç: "Ch", ç: "ch",
};

// In "sʼh" (Isʼhoq) s and h are separate letters.
export const oldToNew = outsideAddresses((text) =>
  normalizeOldLatin(text).replace(new RegExp(`[OoGg]${TURNED}|S[Hh]|sh|C[Hh]|ch`, "g"), (m) => TO_NEW[m]));

export const newToOld = outsideAddresses((text) =>
  text.replace(/[ÖöĞğŞşÇç]/g, (m, i) => {
    const out = FROM_NEW[m];
    const after = text.slice(i + 1, i + 2);
    const before = text.slice(Math.max(i - 1, 0), i);
    // ŞAHAR -> SHAHAR, Şahar -> Shahar
    const upper = isUpper(m) && (isUpper(after) || (!isAlpha(after) && isUpper(before)));
    return upper ? out.toUpperCase() : out;
  }));

const CYRL = Object.fromEntries(
  [..."абвгджзийклмнопрстуфхъыьэўқғҳ"].map((c, i) => [c, [
    "a", "b", "v", "g", "d", "j", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s",
    "t", "u", "f", "x", TUTUQ, "i", "", "e", "o" + TURNED, "q", "g" + TURNED, "h"][i]]));
Object.assign(CYRL, { ё: "yo", ю: "yu", я: "ya", ш: "sh", ч: "ch", щ: "sh" });
const CYRL_VOWELS = new Set("аеёиоуўэюяы");

// Uzbek Cyrillic -> old Latin.
export const cyrlToLatn = outsideAddresses((text) => {
  const out = [];
  const low = text.toLowerCase();
  for (let i = 0; i < low.length; i++) {
    const ch = low[i];
    const prev = i ? low[i - 1] : "";
    const next = low[i + 1] ?? "";
    let r;
    if (ch === "е") r = !isAlpha(prev) || CYRL_VOWELS.has(prev) || "ъь".includes(prev) ? "ye" : "e";
    else if (ch === "ц") r = CYRL_VOWELS.has(prev) ? "ts" : "s";
    else if (ch === "ъ" && next && "еёюя".includes(next)) r = "";
    else if (ch === "с" && next === "ҳ") r = "s" + TUTUQ;
    else if (ch in CYRL) r = CYRL[ch];
    else {
      out.push(text[i]);
      continue;
    }
    if (isUpper(text[i])) {
      const following = text.slice(i + 1, i + 2);
      const shout = isUpper(following) || (!isAlpha(following) && i > 0 && isUpper(text[i - 1]));
      r = shout ? r.toUpperCase() : capitalize(r);
    }
    out.push(r);
  }
  return out.join("");
});

const LATN = Object.fromEntries([..."abvgdjziyklmnoprstufxqhecw"].map((c, i) => [c, [..."абвгджзийклмнопрстуфхқҳецв"][i]]));
Object.assign(LATN, {
  ["o" + TURNED]: "ў", ["g" + TURNED]: "ғ", sh: "ш", ch: "ч", ya: "я", yo: "ё", yu: "ю",
  ["yo" + TURNED]: "йў", ["s" + TUTUQ + "h"]: "сҳ", [TUTUQ]: "ъ",
});
const LATN_VOWELS = new Set("aeiou" + TURNED);

// Old (or new) Latin -> Uzbek Cyrillic.
export const latnToCyrl = outsideAddresses((input) => {
  const text = normalizeOldLatin(newToOld(input));
  const pattern = new RegExp(`yo${TURNED}|s${TUTUQ}h|[og]${TURNED}|sh|ch|ya|yo|yu|ye|[a-z]|(?<=[a-z])${TUTUQ}`, "gi");
  return text.replace(pattern, (m, i) => {
    const tok = m.toLowerCase();
    const prev = i ? text[i - 1].toLowerCase() : "";
    const starts = (!isAlpha(prev) && prev !== TUTUQ) || (prev !== "" && LATN_VOWELS.has(prev));
    let r;
    if (tok === "ye") r = starts ? "е" : "ье";
    else if (tok === "e") r = starts ? "э" : "е";
    else r = LATN[tok];
    if (!isUpper(m[0])) return r;
    return m.length > 1 && isUpper(m) ? r.toUpperCase() : capitalize(r);
  });
});

// Letters missing from the Russian alphabet -> their usual Russian replacements.
export const uzCyrlToRu = (text) =>
  text.replaceAll("Йў", "Ю").replaceAll("йў", "ю").replace(/[ЎўҚқҒғҲҳ]/g, (c) => "УуКкГгХх"["ЎўҚқҒғҲҳ".indexOf(c)]);

export const LANGS = ["uz_latn", "uz_cyrl", "uz_new", "ru", "en"];
export const UZBEK = ["uz_latn", "uz_cyrl", "uz_new"];

export const hasCyrillic = (text) => /[\u0400-\u04ff]/.test(text);

function toUzLatn(values, sources) {
  for (const src of sources) {
    const value = values[src];
    if (!value) continue;
    if (src === "uz_new") return newToOld(value);
    return hasCyrillic(value) ? cyrlToLatn(value) : value;
  }
  return null;
}

// Text in the requested Uzbek script, converted from another Uzbek script if needed.
export function uzbekText(values, lang) {
  if (values[lang]) return values[lang];
  if (lang === "uz_cyrl") {
    const latin = values.uz_latn || values.uz_new;
    return latin ? latnToCyrl(latin) : null;
  }
  const latin = toUzLatn(values, UZBEK);
  return latin && lang === "uz_new" ? oldToNew(latin) : latin;
}

// Name in the requested language: the stored spelling, else an automatic one.
export function personName(values, lang) {
  if (values[lang]) return values[lang];
  if (lang === "uz_cyrl") return uzbekText(values, lang) || values.ru || latnToCyrl(values.en || "");
  if (lang === "ru") return uzCyrlToRu(personName(values, "uz_cyrl"));
  const latin = toUzLatn(values, lang !== "en" ? [...UZBEK, "en", "ru"] : [...UZBEK, "ru"]) || "";
  if (lang === "uz_new") return oldToNew(latin);
  if (lang === "en") return latin.replace(new RegExp(`[${ANY}]`, "g"), "");
  return latin;
}

// Script-, case- and apostrophe-insensitive key for name search. Deliberately lossy: letters
// that Uzbek, Russian and English spellings of one name mix up become the same.
export function fold(input) {
  let text = cyrlToLatn(newToOld(input)).toLowerCase().replace(new RegExp(`[${ANY}ʹ]`, "g"), "");
  text = text.normalize("NFD").replace(/\p{M}/gu, "");
  for (const [a, b] of [["kh", "h"], ["zh", "j"], ["dj", "j"], ["ye", "e"], ["q", "k"], ["x", "h"], ["w", "v"]]) {
    text = text.replaceAll(a, b);
  }
  text = text.replace(/(.)\1+/gu, "$1");
  return (text.match(/[a-z0-9]+/g) ?? []).join(" ");
}

export const splitWords = (text) => text.split(/\s+/).filter(Boolean);

// All spellings of a name as one string; every word is preceded by a space.
export function searchKey(values) {
  const spellings = LANGS.map((lang) => personName(values, lang));
  spellings.push(uzCyrlToRu(personName(values, "uz_cyrl"))); // "ru" itself may be stored with Ў or Қ
  const words = new Set(spellings.flatMap((s) => splitWords(fold(s))));
  return " " + [...words].sort().join(" ");
}

// Matched against fold(), where every alphabet looks the same.
const SURNAME = /(ov|ev|ova|eva|skiy|skaya)$/;
const PATRONYMIC = /(ovich|evich|ich|(ov|ev)a?na|ichna)$/;
const CHILD_OF = /(ogli|ogly|ugli|ugly|uli|kizi|kyzy)$/; // "Olim oʻgʻli", also in one word
const GIVEN = new Set(["yakov", "lev"]);

// Split a name into [surname, given, patronymic] whichever way round it was written.
export function nameParts(values, lang) {
  const words = splitWords(personName(values, lang));
  const parts = (surname = "", given = "", patronymic = "") =>
    Object.assign([surname, given, patronymic], { surname, given, patronymic });
  if (words.length < 2) return parts(words[0]);
  const keys = words.map((w) => fold(w).replaceAll(" ", ""));
  const isSurname = (i) => !GIVEN.has(keys[i]) && SURNAME.test(keys[i]);

  const ordered = (length, patronymic = "") => {
    const first = isSurname(0);
    const last = isSurname(length - 1);
    // Undecided two-word names: Uzbek texts put the given name first, Russian lists the surname.
    const texts = words.length === 2 && UZBEK.some((code) => values[code]);
    if (length > 1 && ((last && !first) || (first === last && texts))) {
      return parts(words[length - 1], words.slice(0, length - 1).join(" "), patronymic);
    }
    return parts(words[0], words.slice(1, length).join(" "), patronymic);
  };

  if (words.length > 2) {
    for (let i = words.length - 1; i > 0; i--) {
      const child = CHILD_OF.exec(keys[i]);
      if (!child && !PATRONYMIC.test(keys[i])) continue;
      const start = child && child[0] === keys[i] ? i - 1 : i;
      const patronymic = words.slice(start, i + 1).join(" ");
      if (start && i + 1 < words.length) return parts(words.slice(i + 1).join(" "), words.slice(0, start).join(" "), patronymic);
      if (start) return ordered(start, patronymic);
    }
  }
  if (words.length === 3 && isSurname(0) && isSurname(2)) return parts(...words);
  return ordered(words.length);
}

// Columns of people to sort by: each part in Latin and in Cyrillic letters.
export function sortKeys(values) {
  const keys = {};
  for (const [lang, suffix] of [["uz_latn", ""], ["ru", "_ru"]]) {
    const parts = nameParts(values, lang);
    for (const part of ["surname", "given", "patronymic"]) {
      keys[part + suffix] = parts[part].toLowerCase().replace(new RegExp(`[${ANY}]`, "g"), "").replaceAll("ё", "е");
    }
  }
  return keys;
}

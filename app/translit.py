"""Conversion between Uzbek scripts, and the search key built on top of it.

New Latin alphabet: Law of the Republic of Uzbekistan ZRU-1184 of 21.10.2026
(https://lex.uz/ru/docs/8549958, in force from 22.04.2027). 28 letters and the
tutuq sign U+02BC: Oʻ -> Ö, Gʻ -> Ğ, Sh -> Ş, Ch -> Ç. "ng" is no longer listed
as a letter, its spelling does not change.
"""
import re
import unicodedata
from typing import NamedTuple

TUTUQ = "\u02bc"  # ʼ
TURNED = "\u02bb"  # ʻ, part of the old letters Oʻ and Gʻ
# People type these instead of ʻ and ʼ. After o/g they mean ʻ, elsewhere ʼ.
_LOOKALIKES = "'`\u2018\u2019\u00b4\u02bb"
_ANY = _LOOKALIKES + TUTUQ

_ADDRESS_START = re.compile("https?://")


def _outside_addresses(convert):
    """Web and e-mail addresses must survive a script change untouched.

    Works word by word: one pattern for whole addresses backtracks badly on long input.
    """
    def convert_word(word: str) -> str:
        if url := _ADDRESS_START.search(word):
            return convert(word[:url.start()]) + word[url.start():]
        local, _, domain = word.partition("@")
        return word if local and "." in domain[1:-1] else convert(word)

    def wrapper(text: str) -> str:
        if "@" not in text and "://" not in text:
            return convert(text)
        return "".join(map(convert_word, re.split(r"(\s+)", text)))

    wrapper.__doc__ = convert.__doc__
    return wrapper


def normalize_old_latin(text: str) -> str:
    """Use the proper characters ʻ and ʼ in old-Latin text."""
    text = re.sub(f"([OoGg])[{_LOOKALIKES}]", rf"\1{TURNED}", text)
    return re.sub(f"(?<=[^\\W\\d_])[{_LOOKALIKES}](?=[^\\W\\d_])",
                  lambda m: m[0] if text[m.start() - 1] in "OoGg" else TUTUQ, text)


_TO_NEW = {"O" + TURNED: "Ö", "o" + TURNED: "ö", "G" + TURNED: "Ğ", "g" + TURNED: "ğ",
           "SH": "Ş", "Sh": "Ş", "sh": "ş", "CH": "Ç", "Ch": "Ç", "ch": "ç"}
_FROM_NEW = {"Ö": "O" + TURNED, "ö": "o" + TURNED, "Ğ": "G" + TURNED, "ğ": "g" + TURNED,
             "Ş": "Sh", "ş": "sh", "Ç": "Ch", "ç": "ch"}
_TO_NEW_RE = re.compile(f"[OoGg]{TURNED}|S[Hh]|sh|C[Hh]|ch")


@_outside_addresses
def old_to_new(text: str) -> str:
    """Old Latin -> new Latin. In "sʼh" (Isʼhoq) s and h are separate letters."""
    return _TO_NEW_RE.sub(lambda m: _TO_NEW[m[0]], normalize_old_latin(text))


@_outside_addresses
def new_to_old(text: str) -> str:
    def repl(m):
        out = _FROM_NEW[m[0]]
        after = text[m.end():m.end() + 1]
        before = text[m.start() - 1:m.start()]
        # ŞAHAR -> SHAHAR, Şahar -> Shahar
        upper = m[0].isupper() and (after.isupper() or (not after.isalpha() and before.isupper()))
        return out.upper() if upper else out

    return re.sub("[ÖöĞğŞşÇç]", repl, text)


_CYRL = dict(zip("абвгджзийклмнопрстуфхъыьэўқғҳ",
                 ["a", "b", "v", "g", "d", "j", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s",
                  "t", "u", "f", "x", TUTUQ, "i", "", "e", "o" + TURNED, "q", "g" + TURNED, "h"]))
_CYRL |= {"ё": "yo", "ю": "yu", "я": "ya", "ш": "sh", "ч": "ch", "щ": "sh"}
_CYRL_VOWELS = set("аеёиоуўэюяы")


@_outside_addresses
def cyrl_to_latn(text: str) -> str:
    """Uzbek Cyrillic -> old Latin."""
    out = []
    low = text.lower()
    for i, ch in enumerate(low):
        prev = low[i - 1] if i else ""
        nxt = low[i + 1] if i + 1 < len(low) else ""
        if ch == "е":
            r = "ye" if not prev.isalpha() or prev in _CYRL_VOWELS or prev in "ъь" else "e"
        elif ch == "ц":
            r = "ts" if prev in _CYRL_VOWELS else "s"
        elif ch == "ъ" and nxt in "еёюя" and nxt:
            r = ""
        elif ch == "с" and nxt == "ҳ":
            r = "s" + TUTUQ
        elif ch in _CYRL:
            r = _CYRL[ch]
        else:
            out.append(text[i])
            continue
        if text[i].isupper():
            following = text[i + 1:i + 2]
            shout = following.isupper() or (not following.isalpha() and i and text[i - 1].isupper())
            r = r.upper() if shout else r[:1].upper() + r[1:]
        out.append(r)
    return "".join(out)


_LATN = dict(zip("abvgdjziyklmnoprstufxqhecw", "абвгджзийклмнопрстуфхқҳецв"))
_LATN |= {"o" + TURNED: "ў", "g" + TURNED: "ғ", "sh": "ш", "ch": "ч", "ya": "я", "yo": "ё", "yu": "ю",
          "yo" + TURNED: "йў", "s" + TUTUQ + "h": "сҳ", TUTUQ: "ъ"}
_LATN_RE = re.compile(
    f"yo{TURNED}|s{TUTUQ}h|[og]{TURNED}|sh|ch|ya|yo|yu|ye|[a-z]|(?<=[a-z]){TUTUQ}", re.I)
_LATN_VOWELS = set("aeiou" + TURNED)


@_outside_addresses
def latn_to_cyrl(text: str) -> str:
    """Old (or new) Latin -> Uzbek Cyrillic."""
    text = normalize_old_latin(new_to_old(text))

    def repl(m):
        tok = m[0].lower()
        prev = text[m.start() - 1].lower() if m.start() else ""
        starts = not prev.isalpha() and prev != TUTUQ or prev in _LATN_VOWELS and prev != ""
        if tok == "ye":
            r = "е" if starts else "ье"
        elif tok == "e":
            r = "э" if starts else "е"
        else:
            r = _LATN[tok]
        if not m[0][0].isupper():
            return r
        return r.upper() if len(m[0]) > 1 and m[0].isupper() else r[:1].upper() + r[1:]

    return _LATN_RE.sub(repl, text)


def uz_cyrl_to_ru(text: str) -> str:
    """Letters missing from the Russian alphabet -> their usual Russian replacements."""
    text = text.replace("Йў", "Ю").replace("йў", "ю")
    return text.translate(str.maketrans("ЎўҚқҒғҲҳ", "УуКкГгХх"))


LANGS = ("uz_latn", "uz_cyrl", "uz_new", "ru", "en")
UZBEK = ("uz_latn", "uz_cyrl", "uz_new")


def has_cyrillic(text: str) -> bool:
    return bool(re.search("[\u0400-\u04ff]", text))


def _to_uz_latn(values: dict, sources: tuple) -> str | None:
    for src in sources:
        if value := values.get(src):
            if src == "uz_new":
                return new_to_old(value)
            return cyrl_to_latn(value) if has_cyrillic(value) else value
    return None


def uzbek_text(values: dict, lang: str) -> str | None:
    """Text in the requested Uzbek script, converted from another Uzbek script if needed."""
    if values.get(lang):
        return values[lang]
    if lang == "uz_cyrl":
        latin = values.get("uz_latn") or values.get("uz_new")
        return latn_to_cyrl(latin) if latin else None
    latin = _to_uz_latn(values, UZBEK)
    return old_to_new(latin) if latin and lang == "uz_new" else latin


def person_name(values: dict, lang: str) -> str:
    """Name in the requested language: the stored spelling, else an automatic one."""
    if values.get(lang):
        return values[lang]
    if lang == "uz_cyrl":
        return uzbek_text(values, lang) or values.get("ru") or latn_to_cyrl(values.get("en") or "")
    if lang == "ru":
        return uz_cyrl_to_ru(person_name(values, "uz_cyrl"))
    latin = _to_uz_latn(values, (*UZBEK, "en", "ru") if lang != "en" else (*UZBEK, "ru")) or ""
    if lang == "uz_new":
        return old_to_new(latin)
    if lang == "en":
        return re.sub(f"[{_ANY}]", "", latin)
    return latin


def fold(text: str) -> str:
    """Script-, case- and apostrophe-insensitive key for name search.

    Deliberately lossy: letters that Uzbek, Russian and English spellings of
    one name mix up (q/k, x/h/kh, ye/e, zh/dj/j) become the same.
    """
    text = re.sub(f"[{_ANY}ʹ]", "", cyrl_to_latn(new_to_old(text)).lower())
    text = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    for a, b in (("kh", "h"), ("zh", "j"), ("dj", "j"), ("ye", "e"), ("q", "k"), ("x", "h"), ("w", "v")):
        text = text.replace(a, b)
    text = re.sub(r"(.)\1+", r"\1", text)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def search_key(values: dict) -> str:
    """All spellings of a name as one string; every word is preceded by a space."""
    spellings = [person_name(values, lang) for lang in LANGS]
    spellings.append(uz_cyrl_to_ru(person_name(values, "uz_cyrl")))  # "ru" itself may be stored with Ў or Қ
    words = {w for spelling in spellings for w in fold(spelling).split()}
    return " " + " ".join(sorted(words))


class NameParts(NamedTuple):
    """Parts of one spelling of a name; an unknown part is empty."""
    surname: str
    given: str
    patronymic: str


# Matched against fold(), where every alphabet looks the same.
_SURNAME = re.compile("(ov|ev|ova|eva|skiy|skaya)$")
_PATRONYMIC = re.compile("(ovich|evich|ich|(ov|ev)a?na|ichna)$")
_CHILD_OF = re.compile("(ogli|ogly|ugli|ugly|uli|kizi|kyzy)$")  # "Olim oʻgʻli", also in one word
_GIVEN = {"yakov", "lev"}


def name_parts(values: dict, lang: str) -> NameParts:
    """Split a name whichever way round it was written: records came from lists that put
    the surname first and from texts that put it last."""
    words = person_name(values, lang).split()
    if len(words) < 2:
        return NameParts(words[0] if words else "", "", "")
    keys = [fold(w).replace(" ", "") for w in words]

    def is_surname(i):
        return keys[i] not in _GIVEN and bool(_SURNAME.search(keys[i]))

    def ordered(rest: range, patronymic: str = "") -> NameParts:
        first, last = is_surname(rest[0]), is_surname(rest[-1])
        # Undecided two-word names: Uzbek texts put the given name first, Russian lists the surname.
        texts = len(words) == 2 and any(values.get(code) for code in UZBEK)
        if len(rest) > 1 and (last and not first or first == last and texts):
            return NameParts(words[rest[-1]], " ".join(words[rest[0]:rest[-1]]), patronymic)
        return NameParts(words[rest[0]], " ".join(words[rest[0] + 1:rest[-1] + 1]), patronymic)

    for i in range(len(words) - 1, 0, -1) if len(words) > 2 else ():
        child = _CHILD_OF.search(keys[i])
        if not child and not _PATRONYMIC.search(keys[i]):
            continue
        start = i - 1 if child and child[0] == keys[i] else i
        patronymic = " ".join(words[start:i + 1])
        if start and i + 1 < len(words):
            return NameParts(" ".join(words[i + 1:]), " ".join(words[:start]), patronymic)
        if start:
            return ordered(range(start), patronymic)
    if len(words) == 3 and is_surname(0) and is_surname(2):
        return NameParts(*words)
    return ordered(range(len(words)))


def sort_keys(values: dict) -> dict:
    """Columns of people to sort by: each part in Latin and in Cyrillic letters."""
    keys = {}
    for lang, suffix in (("uz_latn", ""), ("ru", "_ru")):
        for part, text in name_parts(values, lang)._asdict().items():
            keys[part + suffix] = re.sub(f"[{_ANY}]", "", text.lower()).replace("ё", "е")
    return keys

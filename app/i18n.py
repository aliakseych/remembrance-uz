"""Interface languages, string lookup and choice of localised content."""
import json
import re
import sqlite3
from typing import NamedTuple

from .config import ROOT
from .translit import UZBEK, old_to_new, person_name, uzbek_text

# URL prefix -> language code
SLUGS = {"uz": "uz_latn", "uz-cyrl": "uz_cyrl", "uz-new": "uz_new", "ru": "ru", "en": "en"}
SLUG_OF = {code: slug for slug, code in SLUGS.items()}
HTML_LANG = {"uz_latn": "uz-Latn", "uz_cyrl": "uz-Cyrl", "uz_new": "uz-Latn", "ru": "ru", "en": "en"}
LABELS = {"uz_latn": "Oʻzbekcha", "uz_cyrl": "Ўзбекча", "uz_new": "Özbekça (2026)", "ru": "Русский", "en": "English"}
DEFAULT = "uz_latn"

LOCALES = {code: json.loads((ROOT / f"app/locales/{code}.json").read_text())
           for code in ("ru", "en", "uz_latn", "uz_cyrl")}
LOCALES["uz_new"] = {k: old_to_new(v) for k, v in LOCALES["uz_latn"].items()}


class Content(NamedTuple):
    """Localised content together with the language it is really in."""
    text: str
    lang: str  # HTML lang attribute
    foreign: bool  # no version in the visitor's language, another one is shown

    def __str__(self):
        return self.text

    def __bool__(self):
        return bool(self.text)


def preferred_slug(cookie: str | None, accept_language: str, domain: str | None = None) -> str:
    """Language for a visitor who opened the bare domain: the saved choice, else the
    domain's language, else the browser's."""
    if cookie in SLUGS:
        return cookie
    if domain:
        return domain
    for tag in accept_language.lower().split(","):
        code = tag.split(";")[0].strip()
        if code.startswith("uz-cyrl"):
            return "uz-cyrl"
        if code[:2] in ("uz", "ru", "en"):
            return code[:2]
    return SLUG_OF[DEFAULT]


class Translator:
    def __init__(self, db: sqlite3.Connection, lang: str):
        self.lang = lang
        self.slug = SLUG_OF[lang]
        self.html_lang = HTML_LANG[lang]
        self._strings = LOCALES[lang]
        langs = ("uz_latn", "uz_new") if lang == "uz_new" else (lang, lang)
        # Ordered so that a direct uz_new override wins over a converted uz_latn one.
        edited = {}
        for key, code, value in db.execute(
                "SELECT key, lang, value FROM texts WHERE lang IN (?, ?) ORDER BY lang = 'uz_new'", langs):
            edited[key] = old_to_new(value) if code != lang else value
        if edited:
            self._strings = self._strings | edited

    def __call__(self, key: str, **params) -> str:
        text = self._strings[key]
        for name, value in params.items():
            text = text.replace("{" + name + "}", str(value))
        return text

    def paragraphs(self, key: str) -> list[str]:
        return [p.strip() for p in re.split(r"\n\s*\n", self(key)) if p.strip()]

    def name(self, stored: str) -> str:
        return person_name(json.loads(stored), self.lang)

    def content(self, stored: str) -> Content:
        values = json.loads(stored)
        if self.lang in UZBEK:
            text = uzbek_text(values, self.lang)
        else:
            text = values.get(self.lang)
        if text:
            return Content(text, self.html_lang, False)
        for code in ("ru", "uz_latn", "uz_cyrl", "uz_new", "en"):
            if values.get(code):
                return Content(values[code], HTML_LANG[code], True)
        return Content("", self.html_lang, False)

    def date(self, value: str | None) -> str:
        """'1945', '1945-05' or '1945-05-09' in the visitor's language."""
        if not value:
            return ""
        year, _, rest = value.partition("-")
        if not rest:
            return year
        month, _, day = rest.partition("-")
        if not day:
            return self("date.month", m=self.month(int(month)), y=year)
        return self("date.full", d=int(day), m=self("months.of").split("|")[int(month) - 1], y=year)

    def month(self, number: int) -> str:
        return self("months").split("|")[number - 1]

    def day(self, month: int, day: int) -> str:
        return self("date.day", d=day, m=self("months.of").split("|")[month - 1])

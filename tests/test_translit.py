import time

import pytest

from app.i18n import LOCALES
from app.translit import cyrl_to_latn, fold, latn_to_cyrl, new_to_old, old_to_new, person_name, search_key


@pytest.mark.parametrize("old, new", [
    ("Oʻzbekiston", "Özbekiston"),
    ("O'zbek o‘g‘li, G`ani", "Özbek öğli, Ğani"),
    ("Shahar, SHAHAR, choʻl, CHOʻL", "Şahar, ŞAHAR, çöl, ÇÖL"),
    ("maʼno, san'at", "maʼno, sanʼat"),
    ("Isʼhoq", "Isʼhoq"),  # s and h are separate sounds
    ("tong", "tong"),
    ("https://example.org/shahar va shahar", "https://example.org/shahar va şahar"),
    ("shahar (https://example.org/sh)", "şahar (https://example.org/sh)"),
    ("shoh@choy.uz,\nshoh @shoh", "shoh@choy.uz,\nşoh @şoh"),
])
def test_old_to_new(old, new):
    assert old_to_new(old) == new


@pytest.mark.parametrize("text", ["@" * 50_000, "a@" * 50_000, "http://" * 10_000, " " * 50_000 + "@"])
def test_long_input_is_converted_quickly(text):
    started = time.perf_counter()
    old_to_new(text)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize("new, old", [("ŞAHAR Şahar Çöl", "SHAHAR Shahar Choʻl"), ("Ğani", "Gʻani")])
def test_new_to_old(new, old):
    assert new_to_old(new) == old


@pytest.mark.parametrize("latin, cyrillic", [
    ("Yoʻldoshev", "Йўлдошев"), ("Mirziyoyev", "Мирзиёев"), ("Eʼzoza", "Эъзоза"), ("Gʻayrat", "Ғайрат"),
    ("Isʼhoq", "Исҳоқ"), ("Choʻlpon", "Чўлпон"), ("Abdullayev", "Абдуллаев"), ("Yelena", "Елена"),
])
def test_latin_and_cyrillic_round_trip(latin, cyrillic):
    assert latn_to_cyrl(latin) == cyrillic
    assert cyrl_to_latn(cyrillic) == latin


def test_every_language_gets_a_name_from_any_other():
    stored = {"uz_cyrl": "Йўлдошев Ғайрат"}
    assert person_name(stored, "uz_latn") == "Yoʻldoshev Gʻayrat"
    assert person_name(stored, "uz_new") == "Yöldoshev Ğayrat".replace("sh", "ş")
    assert person_name(stored, "ru") == "Юлдошев Гайрат"
    assert person_name(stored, "en") == "Yoldoshev Gayrat"
    assert person_name({"ru": "Юлдашев"}, "uz_cyrl") == "Юлдашев"


def test_manual_spelling_wins():
    stored = {"uz_latn": "Yoʻldoshev", "ru": "Юлдашев"}
    assert person_name(stored, "ru") == "Юлдашев"


@pytest.mark.parametrize("query", [
    "Joʻrayev Hamid", "JO'RAYEV", "jo‘rayev", "Jorayev", "Jörayev", "Жўраев", "Жураев", "ҳамид", "Хамид", "Khamid",
    "Джураев", "hamid jo", "",
])
def test_search_matches_any_spelling(query):
    key = search_key({"uz_latn": "Joʻrayev Hamid"})
    assert all(f" {word}" in key for word in fold(query).split())


def test_search_does_not_match_other_names():
    assert f" {fold('Karimov')}" not in search_key({"uz_latn": "Joʻrayev Hamid"})


def test_locales_have_the_same_keys_and_placeholders():
    from app.admin import text_shape
    for lang, strings in LOCALES.items():
        assert strings.keys() == LOCALES["ru"].keys(), lang
        for key, value in strings.items():
            assert text_shape(value) == text_shape(LOCALES["ru"][key]), (lang, key)

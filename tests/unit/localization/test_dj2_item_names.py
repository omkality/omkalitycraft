"""Reviewed DJ2 item names apply to staging only, including mod-only translations."""

import json
from hashlib import sha256
from itertools import pairwise
from zipfile import ZipFile

import pytest

from omk.localization.locale_overlay import parse_lang
from scripts.release.apply_dj2_item_names import REVIEW, apply_review

ROD = "item.lightningcraft:rod_6.name"


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode())


def _entry(english, russian, corrected):
    return {
        "en_sha256": sha256(english.encode()).hexdigest(),
        "ru_sha256": sha256(russian.encode()).hexdigest(),
        "text": corrected,
    }


def _jar(root, english, russian):
    path = root / "mods/lightningcraft-2.9.7_1.jar"
    path.parent.mkdir(exist_ok=True)
    with ZipFile(path, "w") as archive:
        archive.writestr("assets/lightningcraft/lang/en_US.lang", english)
        archive.writestr("assets/lightningcraft/lang/ru_RU.lang", russian)
    return path


def _rod_plan():
    plan = json.loads(REVIEW.read_text(encoding="utf-8"))["lightningcraft"]
    plan["entries"] = {ROD: plan["entries"][ROD]}
    return plan


def test_copper_rod_matches_review_and_preserves_every_other_byte(tmp_path):
    plan = _rod_plan()
    jar = _jar(tmp_path, f"{ROD}=Copper Rod\n", "")
    original = jar.read_bytes()
    target = tmp_path / "resources/lightningcraft/lang/ru_ru.lang"
    base = f"\ufeff# DJ2\r\nitem.other.name=Оловянный стержень\r\n{ROD}=Медный сержень"
    _write(target, base)
    review = {"lightningcraft": plan}
    assert apply_review(tmp_path, review) == [target]
    assert target.read_bytes() == base.replace("сержень", "стержень").encode()
    assert apply_review(tmp_path, review) == []
    assert jar.read_bytes() == original


def test_override_jar_name_without_replacing_other_mod_names(tmp_path):
    jar = _jar(tmp_path, "item.x=Rod\nlegacy line", "item.x=Сержень\nitem.y=Другое")
    before = jar.read_bytes()
    review = {
        "lightningcraft": {
            "jar": jar.name,
            "en": "en_US.lang",
            "ru": "ru_RU.lang",
            "entries": {"item.x": _entry("Rod", "Сержень", "Стержень")},
        }
    }
    target = tmp_path / "resources/lightningcraft/lang/ru_ru.lang"
    assert apply_review(tmp_path, review) == [target]
    assert parse_lang(target.read_bytes()) == {"item.x": "Стержень"}
    assert apply_review(tmp_path, review) == []
    assert jar.read_bytes() == before


@pytest.mark.parametrize(
    ("en", "ru"),
    [
        ("Lead Rod", "Медный сержень"),
        ("Copper Rod", "Другой перевод"),
        ("Copper Rod", None),
        ("Copper Rod", f"Медный сержень\n{ROD}=Медный сержень"),
        ("Changed", "Медный стержень"),
    ],
)
def test_drift_in_later_mod_leaves_earlier_overlay_untouched(tmp_path, en, ru):
    first = tmp_path / "resources/contenttweaker/lang/ru_ru.lang"
    _write(first, "item.a=Прошлое")
    _write(first.with_name("en_us.lang"), "item.a=Source")
    _jar(tmp_path, f"{ROD}={en}", "")
    second = tmp_path / "resources/lightningcraft/lang/ru_ru.lang"
    if ru is not None:
        _write(second, f"{ROD}={ru}")
    review = {
        "contenttweaker": {
            "en": "en_us.lang",
            "entries": {"item.a": _entry("Source", "Прошлое", "Новое")},
        },
        "lightningcraft": _rod_plan(),
    }
    with pytest.raises(ValueError):
        apply_review(tmp_path, review)
    assert first.read_text(encoding="utf-8") == "item.a=Прошлое"


def test_rejects_replaced_mod_translation_in_jar(tmp_path):
    jar = _jar(tmp_path, "a=Rod", "a=Другой текст")
    review = {
        "lightningcraft": {
            "jar": jar.name,
            "en": "en_US.lang",
            "ru": "ru_RU.lang",
            "entries": {"a": _entry("Rod", "Сержень", "Стержень")},
        }
    }
    with pytest.raises(ValueError, match="Russian name"):
        apply_review(tmp_path, review)
    assert not (tmp_path / "resources").exists()


def test_rejects_escaping_resource_domain(tmp_path):
    with pytest.raises(ValueError, match="resource domain"):
        apply_review(tmp_path, {"../escape": {}})


def test_review_has_source_guards_and_searchable_russian_labels():
    review = json.loads(REVIEW.read_text(encoding="utf-8"))
    for name, plan in review.items():
        assert plan["entries"]
        assert plan["en"] in {"en_us.lang", "en_US.lang"}
        if "ru" in plan:
            assert plan["ru"] in {"ru_ru.lang", "ru_RU.lang"}
        if name != "contenttweaker":
            assert plan["jar"].endswith(".jar")
        for key, entry in plan["entries"].items():
            for field in ("ru_sha256", "en_sha256"):
                assert len(bytes.fromhex(entry[field])) == 32
            text = entry["text"]
            assert text and text == text.strip()
            assert parse_lang(f"{key}={text}".encode()) == {key: text}
            assert not any(
                (a.isascii() != b.isascii()) and a.isalpha() and b.isalpha()
                for a, b in pairwise(text)
            ), (name, key, text)

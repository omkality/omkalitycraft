from launcher.pack.keybindings import saved_key_labels


def test_reads_forge_control_with_modifier_mouse_and_grave(tmp_path):
    (tmp_path / "options.txt").write_text(
        "lang:ru_ru\nkey_book:37\nkey_mouse:-96\n"
        "key_book:41:SHIFT\nkey_inv:18\nkey_unbound:0\n"
        "key_invalid:17:UNKNOWN\nkey_broken:keycode\n",
        encoding="utf-8",
    )
    assert saved_key_labels(
        tmp_path, "book", "mouse", "inv", "unbound", "invalid", "broken", "missing"
    ) == {"book": "Shift + Ё / `", "mouse": "Кнопка мыши 5", "inv": "E"}


def test_unavailable_options_does_not_invent_a_key(tmp_path):
    assert saved_key_labels(tmp_path, "book") == {}
    (tmp_path / "options.txt").write_bytes(b"key_book:37\xff")
    assert saved_key_labels(tmp_path, "book") == {}


def test_modern_key_names_are_read_from_options(tmp_path):
    (tmp_path / "options.txt").write_text(
        "key_key.ftbquests.quests:key.keyboard.u\nkey_key.inventory:key.keyboard.grave.accent\n"
    )
    assert saved_key_labels(tmp_path, "key.ftbquests.quests", "key.inventory") == {
        "key.ftbquests.quests": "U",
        "key.inventory": "Ё / `",
    }

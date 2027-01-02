"""Merge required fonts and compatible server entries into player-owned files."""

import hashlib
import json
import re
from dataclasses import asdict, replace
from pathlib import Path

from launcher.files import atomic_write, local_file
from launcher.nbt import MAX_BYTES, Tag, read_nbt, write_nbt
from launcher.pack.client_policy import ClientDefaults, DefaultServer
from launcher.releases import Release, ReleaseError, inside

DJ2_MACOS_OPTIONS = {
    "renderDistance": "6",
    "fancyGraphics": "false",
    "ao": "0",
    "renderClouds": "false",
    "entityShadows": "false",
    "particles": "1",
    "mipmapLevels": "0",
    "useVbo": "true",
    "key_key.inventory": "18:NONE",
    "key_key.chat": "20:NONE",
    # Forge serializes Command on macOS as CONTROL. Leave Cmd+F and Cmd+T to JEI.
    "key_roots.keybinds.spell_library": "24:CONTROL",
    "key_key.open_wireless_terminal.desc": "34:CONTROL",
    "key_key.open_wireless_crafting_terminal.desc": "18:CONTROL",
    "key_key.open_wireless_pattern_terminal.desc": "19:CONTROL",
    "key_key.open_wireless_fluid_terminal.desc": "38:CONTROL",
    "key_key.integrateddynamics.logic_programmer_focus_search": "36:CONTROL",
    "key_key.integrateddynamics.logic_programmer_open_rename": "37:CONTROL",
    "key_key.plustic_fruit_salad.desc": "12:CONTROL",
    "key_key.plustic_mots.desc": "13:CONTROL",
}

# Bindings from the previously shipped DJ2 DefaultOptions profile.
_DJ2_MACOS_LEGACY_SHORTCUTS = {
    "key_roots.keybinds.spell_library": "24:SHIFT",
    "key_key.open_wireless_terminal.desc": "20:SHIFT",
    "key_key.open_wireless_crafting_terminal.desc": "18:SHIFT",
    "key_key.open_wireless_pattern_terminal.desc": "19:SHIFT",
    "key_key.open_wireless_fluid_terminal.desc": "33:SHIFT",
}


_CTE2_OPTIONS = {
    "skipMultiplayerWarning": "true",
    "darkMojangStudiosBackground": "true",
    "soundCategory_music": "0.3",
    "soundCategory_ambient": "0.75",
    "soundCategory_record": "0.5",
}
_DISPLAY_OPTIONS = {"fullscreen": "false", "fov": "0.25"}  # (80 - 70) / 40
_CTE2_DISPLAY_OPTIONS = {**_DISPLAY_OPTIONS, "guiScale": "3"}
_CTE2_OPTIONS_DATA_VERSION = "3465"  # Minecraft 1.20.1 uses names for key codes.
_CTE2_PREVIOUS_OPTIONS = {
    "skipMultiplayerWarning": {"false"},
    "darkMojangStudiosBackground": {"false"},
    "soundCategory_music": {"1.0", "0.35563380281690143"},
    "soundCategory_ambient": {"1.0", "0.25704225352112675"},
    "soundCategory_record": {"1.0", "0.5035211267605634"},
}
_CTE2_BINDINGS = {
    "key_key.ftbquests.quests": "key.keyboard.grave.accent",
    "key_key.ftbultimine": "key.keyboard.u",
}
_CTE2_PREVIOUS_BINDINGS = {
    "key_key.ftbquests.quests": "key.keyboard.u",
    "key_key.ftbultimine": "key.keyboard.grave.accent",
}


def _cte2_options(options: dict[str, str], *, first_use: bool) -> dict[str, str]:
    changes = {
        key: value
        for key, value in _CTE2_OPTIONS.items()
        if key not in options
        or (first_use and options[key] in _CTE2_PREVIOUS_OPTIONS[key])
    }
    if "version" not in options:
        changes["version"] = _CTE2_OPTIONS_DATA_VERSION
    bindings = {
        key: value.removesuffix(":NONE")
        for key, value in options.items()
        if key.startswith("key_")
    }
    if first_use and all(
        bindings.get(key) in {None, previous}
        for key, previous in _CTE2_PREVIOUS_BINDINGS.items()
    ):
        other = {value for key, value in bindings.items() if key not in _CTE2_BINDINGS}
        if other.isdisjoint(_CTE2_BINDINGS.values()):
            return changes | _CTE2_BINDINGS
    changes.update(
        (key, value)
        for key, value in _CTE2_BINDINGS.items()
        if key not in bindings and value not in bindings.values()
    )
    return changes


def _replace(folder: Path, filename: str, data: bytes) -> None:
    path = local_file(folder, filename)
    old = path.read_bytes() if path.exists() else None
    if old == data:
        return
    if old is not None:
        backup = local_file(
            folder,
            f".omk-defaults-backups/{hashlib.sha256(old).hexdigest()}-{filename}",
        )
        if not backup.exists():
            atomic_write(backup, old)
    atomic_write(path, data)


def _needs_macos_window_fix(release: Release) -> bool:
    return (
        release.pack_id == "dj2"
        and release.platform.startswith("macos-")
        and release.minecraft == "1.12.2"
        and any(
            item.path == "mods/FullscreenWindowed-1.12-1.6.0-1.jar"
            for item in release.files
        )
    )


def disables_forge_splash(release: Release) -> bool:
    """Return whether the launcher disables Forge's loading screen for this pack."""
    return _needs_macos_window_fix(release) and any(
        item.path == "config/splash.properties" for item in release.files
    )


def _macos_fullscreen(release: Release, folder: Path) -> None:
    # Forge's shared splash context breaks Retina scaling in fullscreen.
    # Apply the override after the installer has checked the signed template.
    if disables_forge_splash(release):
        _disable_forge_splash(folder)
    # FullscreenWindowed 1.6.0 calls LWJGL 2 setResizable on the client
    # thread after window creation. AppKit aborts the process. Leave F11
    # and options.txt's fullscreen preference to Minecraft on macOS.
    if _needs_macos_window_fix(release):
        _disable_borderless(folder)


def _disable_forge_splash(folder: Path) -> None:
    name = "config/splash.properties"
    path = local_file(folder, name)
    if path.stat().st_size > 65536:
        raise ValueError("Unexpected Forge splash configuration size")
    data = path.read_bytes()
    updated, count = re.subn(
        rb"(?im)^([ \t]*enabled[ \t]*[=:][ \t]*)(?:true|false)(?=[ \t]*\r?$)",
        rb"\1false",
        data,
    )
    if not count:
        raise ValueError("Missing Forge splash switch")
    _replace(folder, name, updated)


def _disable_borderless(folder: Path) -> None:
    name = "config/fw.cfg"
    path = local_file(folder, name)
    if path.exists() and path.stat().st_size > 65536:
        raise ValueError("Unexpected FullscreenWindowed configuration size")
    data = path.read_bytes() if path.exists() else b""
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    flag = b"    B:enableFullscreenWindowed=false"
    lines = data.splitlines(keepends=True)
    for index in range(len(lines)):
        if re.fullmatch(rb'(?:"general"|general)\s*\{', lines[index].strip()):
            break
    else:
        prefix = newline if data and not data.endswith(b"\n") else b""
        _replace(
            folder, name, data + prefix + newline.join([b"general {", flag, b"}", b""])
        )
        return
    for pos in range(index + 1, len(lines)):
        if lines[pos].strip() == b"}":
            lines.insert(pos, flag + newline)
            break
        if re.match(rb"^\s*B:enableFullscreenWindowed\s*=", lines[pos]):
            lines[pos] = re.sub(rb"(=[ \t]*)[^\s#]*", rb"\1false", lines[pos], count=1)
            break
    else:
        raise ValueError("Unclosed FullscreenWindowed general section")
    _replace(folder, name, b"".join(lines))


def _previous_keys(record: Path) -> set[str]:
    if not record.exists():
        return set()
    if record.stat().st_size > 32768:
        raise ValueError("Initial keybinding record too large")
    saved = json.loads(record.read_text(encoding="utf-8"))
    values = saved.get("bindings")
    if (
        saved.get("schema") != 1
        or not isinstance(values, list)
        or len(values) > 64
        or any(not isinstance(v, str) or not 1 <= len(v) <= 160 for v in values)
    ):
        raise ValueError("Invalid initial keybinding record")
    return set(values)


def initial_platform_options(release: Release) -> dict[str, str]:
    """Return the launcher defaults for this game version and platform."""
    if release.pack_id == "cte2" and release.minecraft == "1.20.1":
        return dict(_CTE2_DISPLAY_OPTIONS)
    display = (
        _DISPLAY_OPTIONS
        if release.pack_id in {"dj2", "cte2", "horizon", "pumpkin"}
        else {}
    )
    if (
        release.pack_id == "dj2"
        and release.minecraft == "1.12.2"
        and release.platform.startswith("macos-")
    ):
        return display | DJ2_MACOS_OPTIONS
    if release.pack_id == "pumpkin" and release.minecraft == "26.3":
        # The vanilla first-run dialog otherwise takes precedence over quick play.
        return display | {"version": "5023", "onboardAccessibility": "false"}
    if release.pack_id == "horizon":
        return display | {
            "lang": "ru_ru",
            "guiScale": "3",
            "skipMultiplayerWarning": "true",
        }
    return dict(display)


def macos_shortcut_changes(options: dict[str, str]) -> dict[str, str]:
    """Return replacements for shipped Shift combinations with a free Command slot."""
    occupied = {value for key, value in options.items() if key.startswith("key_")}
    changes = {}
    for key, legacy in _DJ2_MACOS_LEGACY_SHORTCUTS.items():
        replacement = DJ2_MACOS_OPTIONS[key]
        if options.get(key) == legacy and replacement not in occupied:
            changes[key] = replacement
    return changes


def _window_migration(
    folder: Path,
    defaults: dict[str, str],
    current: dict[str, str],
    changes: dict[str, str],
) -> Path | None:
    if "fullscreen" not in defaults:
        return None
    record = local_file(folder, ".omk-windowed-v1")
    if record.exists():
        return None
    # Migrate each existing instance once. Later F11 choices win.
    changes["fullscreen"] = defaults["fullscreen"]
    for key in ("overrideWidth", "overrideHeight"):
        if key in current:
            changes[key] = "0"
    return record


def _record_migrations(*records: Path | None) -> None:
    for record in records:
        if record is not None:
            atomic_write(record, b"1\n")


def _options(
    folder: Path,
    defaults: ClientDefaults,
    *,
    platform_options: dict[str, str],
    cte2_first_use: bool | None = None,
) -> None:
    path = local_file(folder, "options.txt")
    exists = path.exists()
    source = (
        local_file(folder, "config/defaultoptions/options.txt")
        if cte2_first_use is not None and not exists
        else path
    )
    if source.exists() and source.stat().st_size > MAX_BYTES:
        raise ValueError("Options file too large")
    lines = source.read_text(encoding="utf-8").splitlines() if source.exists() else []
    options = dict(line.split(":", 1) for line in lines if ":" in line)
    packs = json.loads(options.get("resourcePacks", "[]"))
    if (
        not isinstance(packs, list)
        or len(packs) > 100
        or any(not isinstance(name, str) for name in packs)
    ):
        raise ValueError("Invalid active resource packs")
    changed = {
        "resourcePacks": json.dumps(
            list(dict.fromkeys([*packs, *defaults.resourcepacks])), ensure_ascii=False
        )
    }
    if defaults.language and "lang" not in options:
        changed["lang"] = defaults.language
    if defaults.unicode_font is not None:
        changed["forceUnicodeFont"] = str(defaults.unicode_font).lower()
    changed.update(
        (key, value) for key, value in defaults.initial_options if key not in options
    )
    key_record = local_file(folder, ".omk-initial-keybindings.json")
    previous_keys = set()
    if defaults.initial_keybindings and exists:
        previous_keys = _previous_keys(key_record)
    changed.update(
        ("key_" + binding, str(code))
        for binding, code in defaults.initial_keybindings
        if binding not in previous_keys and "key_" + binding not in options
    )
    # A shipped DefaultOptions template may still specify the old scale. Only
    # an existing player's options.txt takes precedence over display defaults.
    changed.update(
        (key, value)
        for key, value in platform_options.items()
        if not exists or key not in options
    )
    window_record = _window_migration(folder, platform_options, options, changed)
    if cte2_first_use is not None:
        changed.update(_cte2_options(options, first_use=cte2_first_use))
    migration_record = None
    if any(key.startswith("key_") for key in platform_options):
        record = local_file(folder, ".omk-dj2-macos-shortcuts-v1")
        if not record.exists():
            changed.update(macos_shortcut_changes(options))
            migration_record = record
    if not exists or any(options.get(key) != value for key, value in changed.items()):
        output = [line for line in lines if line.split(":", 1)[0] not in changed]
        output.extend(f"{key}:{value}" for key, value in changed.items())
        _replace(folder, "options.txt", ("\n".join(output) + "\n").encode())
    if defaults.initial_keybindings:
        data = json.dumps(
            {"schema": 1, "bindings": [k for k, _ in defaults.initial_keybindings]},
            ensure_ascii=False,
        ).encode()
        if not key_record.exists() or key_record.read_bytes() != data:
            atomic_write(key_record, data)
    _record_migrations(migration_record, window_record)


def use_work_area(release: Release, folder: Path) -> bool:
    """Size the initial window without overwriting a player's saved dimensions."""
    if "fullscreen" not in initial_platform_options(release):
        return False
    path = local_file(folder, "options.txt")
    try:
        if path.stat().st_size > MAX_BYTES:
            return False
        lines = path.read_text(encoding="utf-8").splitlines()
        options = dict(line.split(":", 1) for line in lines if ":" in line)
        fullscreen = options.get("fullscreen")
        # DJ2 creates a window before applying saved fullscreen at the menu.
        # This is also the drawable LWJGL 2 returns to after F11 on Retina.
        restore = (
            fullscreen == "true"
            and release.platform == "macos-arm64"
            and disables_forge_splash(release)
        )
        return (fullscreen == "false" or restore) and not all(
            int(options.get(key, "0")) > 0
            for key in ("overrideWidth", "overrideHeight")
        )
    except OSError, ValueError:
        return False


def _remember_platform_keys(folder: Path, options: dict[str, str]) -> None:
    # DefaultOptions 9.2.8 resets any binding it has not seen in knownkeys.txt,
    # even when options.txt already contains a value for that binding.
    path = local_file(folder, "knownkeys.txt")
    if path.exists() and path.stat().st_size > MAX_BYTES:
        raise ValueError("Known keys file too large")
    old = path.read_bytes() if path.exists() else b""
    seen = set(old.splitlines())
    bindings = (
        key.removeprefix("key_").encode("ascii")
        for key in options
        if key.startswith("key_")
    )
    additions = [binding for binding in bindings if binding not in seen]
    if additions:
        separator = b"\n" if old and not old.endswith(b"\n") else b""
        _replace(
            folder, "knownkeys.txt", old + separator + b"\n".join(additions) + b"\n"
        )


def _servers(folder: Path, defaults: ClientDefaults) -> None:
    record = local_file(folder, ".omk-client-defaults.json")
    try:
        if record.exists() and record.stat().st_size > 65536:
            raise ValueError("Defaults record too large")
        previous = (
            json.loads(record.read_text(encoding="utf-8"))["servers"]
            if record.exists()
            else []
        )
    except OSError, ValueError, KeyError:
        previous = []
    if not defaults.servers and not previous:
        return
    path = local_file(folder, "servers.dat")
    if path.exists() and path.stat().st_size > MAX_BYTES:
        raise ValueError("Server list too large")
    name, root = read_nbt(path.read_bytes()) if path.exists() else ("", {})
    old_list = root.get("servers", Tag(9, (10, [])))
    if old_list.kind != 9 or (old_list.value[0] != 10 and old_list.value != (0, [])):
        raise ValueError("Invalid server list")
    entries = old_list.value[1]
    managed = {
        (entry["name"], entry["address"])
        for entry in previous
        if isinstance(entry, dict)
        and isinstance(entry.get("name"), str)
        and isinstance(entry.get("address"), str)
    }
    current = {(server.name, server.address) for server in defaults.servers}
    retained = [
        entry
        for entry in entries
        if (
            entry.value.get("name", Tag(8, "")).value,
            entry.value.get("ip", Tag(8, "")).value,
        )
        not in managed | current
    ]
    by_pair = {
        (
            entry.value.get("name", Tag(8, "")).value,
            entry.value.get("ip", Tag(8, "")).value,
        ): entry
        for entry in entries
    }
    previous_ids = {
        entry.get("id"): (entry.get("name"), entry.get("address"))
        for entry in previous
        if isinstance(entry, dict)
    }
    added = []
    for server in defaults.servers:
        existing = by_pair.get((server.name, server.address)) or by_pair.get(
            previous_ids.get(server.id)
        )
        properties = (
            dict(existing.value)
            if existing is not None
            else {"acceptTextures": Tag(1, 0)}
        )
        properties.update(name=Tag(8, server.name), ip=Tag(8, server.address))
        added.append(Tag(10, properties))
    root["servers"] = Tag(9, (10, [*added, *retained]))
    _replace(folder, "servers.dat", write_nbt(name, root))
    atomic_write(
        record,
        json.dumps(
            {"servers": [asdict(server) for server in defaults.servers]}
        ).encode(),
    )


def prepare_client_defaults(release: Release, folder: Path) -> None:
    """Initialize game options and the project server entry in a portable instance."""
    raw = release.launch.get("client_defaults")
    platform_options = initial_platform_options(release)
    if raw is None and not platform_options:
        return
    try:
        defaults = ClientDefaults.parse({} if raw is None else raw)
        if release.pack_id == "horizon":
            defaults = replace(
                defaults,
                servers=(
                    DefaultServer(
                        "horizon", "OmkalityCraft · Horizon", release.launch["server"]
                    ),
                ),
            )
        cte2_record = (
            local_file(folder, ".omk-cte2-client-defaults-v1")
            if release.pack_id == "cte2" and release.minecraft == "1.20.1"
            else None
        )
        if release.pack_id == "dj2":
            _macos_fullscreen(release, folder)
            # The signed presets still supply the server identity and address.
            defaults = replace(
                defaults,
                servers=tuple(
                    replace(server, name="Divine Journey 2 RU")
                    if server.id == "dj2"
                    else server
                    for server in defaults.servers
                ),
            )
        for name in defaults.resourcepacks:
            path = inside(folder, "resourcepacks/" + name)
            if not (
                path.is_file()
                if name.endswith(".zip")
                else (path / "pack.mcmeta").is_file()
            ):
                raise ValueError("Required font resource pack missing")
        if (
            defaults.resourcepacks
            or defaults.language
            or defaults.unicode_font is not None
            or defaults.initial_keybindings
            or defaults.initial_options
            or platform_options
            or cte2_record is not None
        ):
            first_use = None if cte2_record is None else not cte2_record.exists()
            _options(
                folder,
                defaults,
                platform_options=platform_options,
                cte2_first_use=first_use,
            )
            if first_use and cte2_record is not None:
                atomic_write(cte2_record, b"1\n")
        if any(key.startswith("key_") for key in platform_options):
            _remember_platform_keys(folder, platform_options)
        _servers(folder, defaults)
        for config in defaults.initial_configs:
            path = local_file(folder, config.path)
            if not path.exists():
                atomic_write(
                    path,
                    (
                        json.dumps(config.content, ensure_ascii=False, indent=2) + "\n"
                    ).encode(),
                )
    except OSError, ValueError, TypeError, KeyError, AttributeError:
        raise ReleaseError(
            "Не удалось подготовить настройки игры. Проверьте options.txt, servers.dat "
            "и папку настроек карты; изменённые файлы имеют резервные копии."
        ) from None

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_guide_color_profile_is_shared_and_preserves_the_accepted_plain_text():
    server = ROOT / "profiles/server-defaults/dj2/omkalitycore-welcome.properties"
    client = ROOT / (
        "mods/forge-1.12.2/client/resources/assets/omkalityclient/"
        "guides/dj2-2.23.4.properties"
    )
    raw = server.read_bytes()
    assert len(raw) < 16384
    client_lines = client.read_text(encoding="utf-8").splitlines()
    text = raw.decode("utf-8")
    # Installed client builds still match the legacy RTP line for chat timing.
    fields = dict(line.split("=", 1) for line in text.splitlines())
    for line in client_lines:
        key, value = line.split("=", 1)
        if key != "line.4":
            assert value in fields.values()
    assert fields.pop("schema") == "1"
    plain = [
        re.sub("§[0-9a-fk-or]", "", value, flags=re.I) for value in fields.values()
    ]
    assert list(fields) == [f"line.{i}" for i in range(1, 9)]
    assert plain == [
        "OmkalityCraft · Короткая памятка",
        "/sethome <имя> — сохранить дом; /home <имя> — вернуться домой.",
        "/spawn — спавн; /resource — ресурсный мир.",
        "/rtp — случайная точка в основном мире.",
        "На игрока: 3 дома и 50 чанков привата. Приваты — через карту FTB.",
        "В инвентаре нажмите «Занятые чанки» слева сверху. ЛКМ занимает чанк, ПКМ снимает приват.",
        "Подробности в лаунчере, раздел «Памятка игрока» → «Приваты».",
        "/guide — показать эту памятку снова.",
    ]
    assert set(re.findall("§(.)", text)) == {"3", "7", "8", "f"}
    assert all(len(value.encode("utf-16-le")) // 2 <= 240 for value in fields.values())

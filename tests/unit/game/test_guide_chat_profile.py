import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_guide_color_profile_matches_the_client_and_links_claim_help():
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
    guide = {key: value for key, value in fields.items() if key.startswith("line.")}
    claims = {key: value for key, value in fields.items() if key.startswith("claims.")}
    plain = [re.sub("§[0-9a-fk-or]", "", value, flags=re.I) for value in guide.values()]
    assert list(guide) == [f"line.{i}" for i in range(1, 9)]
    assert plain == [
        "OmkalityCraft · Короткая памятка",
        "/sethome <имя> — сохранить дом; /home <имя> — вернуться домой.",
        "/spawn — спавн; /resource — ресурсный мир.",
        "/rtp — случайная точка в основном мире.",
        "/homes — список домов; /delhome <имя> — удалить дом.",
        "/tpa <ник> — запросить телепорт; /tpaccept — принять, /tpdeny — отклонить.",
        "/rghelp — инструкция по приватам FTB; /world — текущее измерение.",
        "/guide — показать эту памятку снова.",
    ]
    assert list(claims) == [f"claims.{i}" for i in range(1, 5)]
    assert "Занятые чанки" in claims["claims.2"]
    assert set(re.findall("§(.)", text)) == {"3", "7", "8", "f"}
    assert all(len(value.encode("utf-16-le")) // 2 <= 240 for value in fields.values())

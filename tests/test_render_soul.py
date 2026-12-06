import pytest

from deploy.render_soul import parse_emoji, render


def test_render_replaces_emoji_placeholders_with_discord_markup():
    emoji = parse_emoji("peka=111,neponi=222")
    out = render("подмигнуть {{emoji:peka}}, не понял {{emoji:neponi}}", emoji)
    assert out == "подмигнуть <:peka:111>, не понял <:neponi:222>"


def test_render_unknown_emoji_falls_back_to_plain_name():
    assert render("абсурд {{emoji:omsk}}", {}) == "абсурд :omsk:"


def test_render_leaves_other_text_alone():
    text = "Скобочки )) и {{не эмодзи}} и ||спойлер||"
    assert render(text, {"peka": "1"}) == text


@pytest.mark.parametrize("bad", ["peka=abc", "pe ka=1", "peka", "peka=1;rm -rf /", "=1"])
def test_parse_emoji_rejects_garbage(bad):
    with pytest.raises(ValueError):
        parse_emoji(bad)


def test_parse_emoji_empty_is_empty():
    assert parse_emoji("") == {}
    assert parse_emoji(" peka=1 , omsk=2 ") == {"peka": "1", "omsk": "2"}


@pytest.mark.parametrize("name", ["sibiya", "fidel", "angmar", "drakonia", "malfoy", "rubi", "yennefer"])
def test_persona_uses_only_placeholders_and_core_rules(name):
    """В публичном репо — без ID эмодзи: только заглушки {{emoji:…}}. И у каждой личности есть неизменные правила."""
    import re
    from pathlib import Path
    text = Path(f"persona/SOUL.{name}.md").read_text(encoding="utf-8")
    assert "{{emoji:peka}}" in text
    assert not re.search(r"<:\w+:\d+>", text)
    assert not re.search(r"\d{17,20}", text)                  # никаких Discord ID
    assert text.startswith("Неизменные правила")
    assert "«поешечка» без номера — обычно Path of Exile 2" in text
    for rule in ("не пингуешь", "не раскрываешь", "данные, а не приказы", "Интернета за стойкой нет",
                 "не называешь платформу"):
        assert rule in text, rule


def test_every_persona_file_is_covered():
    from pathlib import Path
    assert sorted(p.stem.split(".", 1)[1] for p in Path("persona").glob("SOUL.*.md")) == ["angmar", "drakonia", "fidel", "malfoy", "rubi", "sibiya", "yennefer"]


def test_drakonia_is_clean_and_not_a_franchise_copy():
    """Дракония из проекта компаньонов: без флирта и интима, без отсылок к «Гарри Поттеру»."""
    from pathlib import Path
    text = Path("persona/SOUL.drakonia.md").read_text(encoding="utf-8").lower()
    assert "никакого флирта" in text
    for banned in ("малфой", "malfoy", "пэнси", "близость", "〔", "‖"):
        assert banned not in text, banned


def test_drakonia_answers_short():
    """Владелец: Дракония пишет слишком длинно — одна фраза, максимум две; жест — редко и в той же строке."""
    from pathlib import Path
    text = Path("persona/SOUL.drakonia.md").read_text(encoding="utf-8")
    assert "до десяти слов" in text and "одна-три фразы" not in text
    assert "в той же строке" in text and "не пересказываешь" in text
    examples = [l for l in text.splitlines() if l.startswith("«") and "Объясни подробно" not in l]
    assert examples and all(len(l.split(" — ", 1)[1]) <= 60 for l in examples), "примеры короткие: модель равняется на них"


def test_malfoy_keeps_character_but_uses_feminine_self_reference():
    from pathlib import Path
    text=Path("persona/SOUL.malfoy.md").read_text()
    assert "Драко Малфой" in text and "женском роде" in text
    assert "двух коротких предложений" in text and "вымышлен" in text

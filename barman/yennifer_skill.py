"""Profile-local /душни skill and the last published punches."""
import json
import re
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from .battle_examples import example_index
from .passive import IDLE_LINES, LOW_LINES, MEDIUM_LINES

HEADER = """---
name: yennifer-dushni
description: Подача Йенифер только в режиме /душни.
---
Одна конкретная деталь, один неожиданный поворот. Ставь ударное слово в конец.
Остановись, когда панч прозвучал. Примеры показывают приём. Сочини свой текст.
"""


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        out.write(text)
    Path(out.name).replace(path)


def skill_path(home):
    return home / "skills" / "yennifer-dushni" / "SKILL.md"


def skill(home):
    path = skill_path(home)
    if not path.exists():
        write(path, HEADER)
    return path.read_text(encoding="utf-8")


def add_rule(home, rule):
    rule = " ".join(rule.split())
    if not 3 <= len(rule) <= 240:
        raise ValueError("Правка должна занимать от 3 до 240 символов.")
    previous = skill(home)
    rules = [line for line in previous.splitlines() if line.startswith("- ") and line != "- " + rule]
    write(skill_path(home), HEADER + "\nПравки владельца, поздние важнее:\n" +
          "\n".join((rules + ["- " + rule])[-20:]) + "\n")


def recent(home):
    path = home / "barman" / "yennifer-recent.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def published(home, text):
    write(home / "barman" / "yennifer-recent.json",
          json.dumps((recent(home) + [text])[-128:], ensure_ascii=False))


def words(text):
    return tuple(re.findall(r"\w+", text.casefold().replace("ё", "е")))


@lru_cache(maxsize=1)
def examples():
    _, index = example_index()
    return tuple(words(line) for line in (*IDLE_LINES, *LOW_LINES, *MEDIUM_LINES,
                                         *(row["output"] for row, _, _ in index)))


def repeated(text, history):
    candidate = words(text)
    phrases = {candidate[i:i+5] for i in range(len(candidate)-4)}
    for old in (*examples(), *map(words, history)):
        if candidate == old or any(old[i:i+5] in phrases for i in range(len(old)-4)):
            return True
    return False

#!/usr/bin/env python3
"""Автовыпуск продукта — решение участника команды, а не кита (#1548).

Workflow `ai-ops-release.yml` ставится в каждую дочку выключенным. Включать его молча нельзя: тег и
GitHub Release — публичное действие от имени проекта. Поэтому кит СПРАШИВАЕТ: после установки и после
каждого обновления, пока в `.ai-ops.yaml` нет `release.enabled`, печатается вопрос. Агент передаёт его
человеку, ответ записывает команда:

    ./ai-ops auto-release yes   — включить
    ./ai-ops auto-release no    — отказаться (больше не спрошу)
    ./ai-ops auto-release       — что решено сейчас

Запись правит `.ai-ops.yaml` построчно и сохраняет комментарии владельца; результат перечитывается
YAML-парсером, и при расхождении файл возвращается как был.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

CONFIG = ".ai-ops.yaml"
QUESTION = (
    "Собирать выпуски проекта автоматически? Когда в main приходит новая версия (VERSION, package.json, "
    "pyproject.toml или Cargo.toml) без тега, CI прогонит сборку и тесты и сам поставит тег vX.Y.Z "
    "с описанием из CHANGELOG.md. Не прошла проверка — тега нет. "
    "«Да» — ./ai-ops auto-release yes, «нет» — ./ai-ops auto-release no (больше не спрошу).")
ANSWERS = {"yes": True, "да": True, "on": True, "no": False, "нет": False, "off": False}


def decision(root) -> bool | None:
    """True/False — решено; None — не решено (поля нет) или конфиг не читается."""
    try:
        cfg = yaml.safe_load((Path(root) / CONFIG).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, UnicodeError):
        return None
    value = (cfg.get("release") or {}).get("enabled") if isinstance(cfg, dict) else None
    return value if isinstance(value, bool) else None


def offer(root) -> str | None:
    """Вопрос, если решения ещё нет и дочка установлена. -> текст | None."""
    if not (Path(root) / CONFIG).is_file() or decision(root) is not None:
        return None
    return QUESTION


def _with_enabled(text: str, value: bool) -> str:
    flag = "true" if value else "false"
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(r"release:\s*(#.*)?$", line.rstrip("\r\n"))), None)
    if start is None:
        sep = "" if not text or text.endswith("\n") else "\n"
        return f"{text}{sep}release:\n  enabled: {flag}\n"
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][:1] in " \t#"):
        end += 1
    for i in range(start + 1, end):
        m = re.match(r"(\s+)enabled:\s*[^#\r\n]*?(\s*#.*)?(\r?\n)?$", lines[i])
        if m:
            lines[i] = f"{m.group(1)}enabled: {flag}{m.group(2) or ''}{m.group(3) or ''}"
            return "".join(lines)
    newline = "\r\n" if lines[start].endswith("\r\n") else "\n"
    lines.insert(start + 1, f"  enabled: {flag}{newline}")
    return "".join(lines)


def _without_enabled(text):
    data = yaml.safe_load(text) or {}
    if isinstance(data, dict) and isinstance(data.get("release"), dict):
        data["release"] = {k: v for k, v in data["release"].items() if k != "enabled"}
    if isinstance(data, dict) and not data.get("release") and "release" in data:
        data.pop("release")                     # пустой блок и отсутствие блока — одно и то же
    return data


def record(root, value: bool) -> str:
    path = Path(root) / CONFIG
    before = path.read_bytes()
    text = before.decode("utf-8")
    new = _with_enabled(text, value)
    # Кроме release.enabled не меняется ничего — иначе отказ (например, `release: {…}` в одну строку:
    # второй блок `release:` молча перекрыл бы первый вместе с настройками владельца).
    if _without_enabled(new) != _without_enabled(text) or sum(
            1 for line in new.splitlines() if re.match(r"release\s*:", line)) > 1:
        raise ValueError(f"разметку release в {CONFIG} не удалось править безопасно — впишите "
                         f"release.enabled: {'true' if value else 'false'} вручную")
    path.write_bytes(new.encode("utf-8"))
    if decision(root) is not value:
        path.write_bytes(before)
        raise ValueError(f"не удалось записать release.enabled в {CONFIG} — файл оставлен как был")
    return ("Автовыпуск включён: release.enabled: true. Закоммитьте .ai-ops.yaml — с этого коммита в main "
            "новая версия без тега будет проверена и выпущена." if value else
            "Автовыпуск выключен: release.enabled: false. Больше не спрошу; включить — ./ai-ops auto-release yes.")


def main(argv) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(".")
    answer = argv[2].lower() if len(argv) > 2 else None
    if not (root / CONFIG).is_file():
        print(f"нет {CONFIG} в {root} — кит здесь не установлен", file=sys.stderr)
        return 2
    if answer is None:
        state = decision(root)
        print({True: "Автовыпуск включён.", False: "Автовыпуск выключен."}.get(state, QUESTION))
        return 0
    if answer not in ANSWERS:
        print("Использование: ./ai-ops auto-release [yes|no]", file=sys.stderr)
        return 2
    try:
        print(record(root, ANSWERS[answer]))
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

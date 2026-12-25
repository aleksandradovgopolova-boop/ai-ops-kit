#!/usr/bin/env python3
"""
build-rules.py — единый генератор представлений Архитектурной конституции.

Источник истины: ARCHITECTURE_CONSTITUTION.md
Производит:
  - arch.rules.md  — оперативный слой (одна строка на правило) для контекста агента
  - rules.yaml     — машинный реестр для доставки, гейтов и валидаторов

В ОТЛИЧИЕ от uiux-генератора уровень/severity/гейт НЕ выводятся эвристикой из глаголов: они —
явные машинные поля статьи в источнике (`- **Уровень:** ...` и т. п.). Разбор детерминирован, а
не угадывает; поэтому колонка «Исполнение» (parent/child/both/none/meta) честна по построению.

Использование:  python scripts/build-rules.py [path/to/ARCHITECTURE_CONSTITUTION.md]
"""
import importlib.util
import sys
from pathlib import Path

# Загрузка относительно генератора сохраняет запуск из произвольного каталога.
_here = Path(__file__).resolve()
_spec = importlib.util.spec_from_file_location("_constitution_rules", _here.parents[2] / "_constitution_rules.py")
_rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rules)

SOURCE = "ARCHITECTURE_CONSTITUTION.md"
FILENAME = "arch.rules.md"
TITLE = "Архитектурной"
SRC = sys.argv[1] if len(sys.argv) > 1 else _here.parents[1] / SOURCE

# Префикс ID -> часть конституции. Детерминированно, без разбора заголовков частей.
PREFIX_PART = {"HON": "preamble", "ARCH": "I", "CODE": "II", "SEC": "III", "DATA": "IV"}
PART_TITLE = {
    "preamble": "Преамбула — Честность",
    "I": "Часть I — Архитектура (макро)",
    "II": "Часть II — Код (микро)",
    "III": "Часть III — Безопасность",
    "IV": "Часть IV — Данные и API-контракты",
}


def parse(md: str):
    return _rules.parse(md, prefix_part=PREFIX_PART)


def emit_rules_yaml(rules):
    return _rules.emit_rules_yaml(rules, TITLE, SOURCE)


def emit_rules_md(rules):
    return _rules.emit_rules_md(rules, TITLE, SOURCE, FILENAME, PART_TITLE)


def main():
    _rules.build(SRC, FILENAME, parse, emit_rules_md, emit_rules_yaml)


if __name__ == "__main__":
    main()

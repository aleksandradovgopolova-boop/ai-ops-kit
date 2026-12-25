#!/usr/bin/env python3
"""
build-rules.py — единый генератор представлений Продуктовой конституции.

Источник истины: PRODUCT_CONSTITUTION.md
Производит:
  - product.rules.md — оперативный слой (одна строка на правило) для контекста агента
  - rules.yaml       — машинный реестр для доставки, гейтов и валидаторов

По образцу арх-генератора: уровень/severity/гейт НЕ выводятся эвристикой из глаголов — это явные
машинные поля статьи в источнике (`- **Уровень:** ...` и т. п.). Разбор детерминирован, поэтому
колонка «Исполнение» (parent/child/both/none/meta) честна по построению.

ОТЛИЧИЕ от арх-генератора: у продукта один префикс ID (`PROD`), но две части. Часть статьи не
выводится из префикса, а берётся из ближайшего сверху заголовка `# Часть …`/`# Преамбула …` —
детерминированно по тексту источника, без эвристики.

Использование:  python scripts/build-rules.py [path/to/PRODUCT_CONSTITUTION.md]
"""
import importlib.util
import sys
from pathlib import Path

# Загрузка относительно генератора сохраняет запуск из произвольного каталога.
_here = Path(__file__).resolve()
_spec = importlib.util.spec_from_file_location("_constitution_rules", _here.parents[2] / "_constitution_rules.py")
_rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rules)

SOURCE = "PRODUCT_CONSTITUTION.md"
FILENAME = "product.rules.md"
TITLE = "Продуктовой"
SRC = sys.argv[1] if len(sys.argv) > 1 else _here.parents[1] / SOURCE

PART_TITLE = {
    "I": "Часть I — Ценность и решения",
    "II": "Часть II — Реестр, discovery и охват",
}
# Заголовок части в источнике -> ключ части. Преамбула статей не несёт (она прозаическая).
PART_HEADER_KEY = {
    "# Часть I.": "I",
    "# Часть II.": "II",
}


def parse(md: str):
    return _rules.parse(md, part_headers=PART_HEADER_KEY)


def emit_rules_yaml(rules):
    return _rules.emit_rules_yaml(rules, TITLE, SOURCE)


def emit_rules_md(rules):
    return _rules.emit_rules_md(rules, TITLE, SOURCE, FILENAME, PART_TITLE)


def main():
    _rules.build(SRC, FILENAME, parse, emit_rules_md, emit_rules_yaml)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Сторож фантомных отметок о выполнении — вход процессом (#1404, гейт `phantom_completion`).

Отметка `[x]` в плане задачи (`openspec/changes/<id>/tasks.md`) или в критериях приёмки
(`features/<wid>/spec.yaml -> sections.acceptance_criteria`, явные `--file`) обязана называть
существующий файл реализации или теста. Документация доказательством не является. Логика и
честная граница доказательства — в `ai_ops_kit/checks/phantom_completion.py`; здесь только
разбор аргументов и вывод.

Использование:
  validate_phantom_completion.py [<корень>] [--file <markdown>]... [--json]
Возврат 0 — clean или not_applicable; 1 — phantom или unverified (непрочитанное зелёным не бывает).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:                                          # валидатор двурежимен (см. AGENTS.md)
    from ai_ops_kit.validation import _bootstrap   # noqa: F401 — импорт пакетом
except ImportError:
    import _bootstrap                              # noqa: F401 — запуск скриптом

from ai_ops_kit.checks import phantom_completion   # noqa: E402

_GREEN = {"clean", "not_applicable"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Сторож фантомных отметок о выполнении")
    ap.add_argument("root", nargs="?", default=".", help="корень репозитория (по умолчанию .)")
    ap.add_argument("--file", action="append", default=[],
                    help="дополнительный markdown с отметками (например TaskBrief.md)")
    ap.add_argument("--json", action="store_true", help="машиночитаемый отчёт")
    args = ap.parse_args(argv)
    root = Path(args.root)
    files = [Path(f) if Path(f).is_absolute() else root / f for f in args.file]
    rep = phantom_completion.scan(root, files=files)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print("\n".join(phantom_completion.render(rep)))
    return 0 if rep["verdict"] in _GREEN else 1


if __name__ == "__main__":
    sys.exit(main())

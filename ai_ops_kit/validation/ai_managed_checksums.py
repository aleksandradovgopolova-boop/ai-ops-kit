#!/usr/bin/env python3
"""Контроль целостности managed-слоя (.ai/managed) AI-first системы — Фаза 4.

Обнаруживает прямую (ручную) правку managed-файлов: parent записывает sha256 всех
managed-файлов в `.checksums.json`; перед обновлением суммы пересчитываются, и любое
расхождение (changed / added / removed) означает, что managed-файл трогали вручную —
обновление в этом случае должно остановиться (Section 28), а не перезаписать молча.

Режимы:
  generate [root]  — пересчитать и записать <root>/.checksums.json
  verify   [root]  — пересчитать и сравнить с <root>/.checksums.json (exit 1 при drift)
  verify-release [root] [kit] — сверить с файлами выпуска кита (#1639; в CI дочки — клон на теге)

root по умолчанию — пример-фикстура child-install (для CI).
Метаданные install (.checksums.json, .provenance.json, .update-lock) в сумму не входят.
Требует только стандартную библиотеку.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path.cwd()
DEFAULT_ROOT = REPO_ROOT / ".ai" / "managed"
CHECKSUMS_NAME = ".checksums.json"
EXCLUDE = {CHECKSUMS_NAME, ".provenance.json", ".update-lock"}
ALGO = "sha256"


def sha256(path):
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def is_interpreter_artifact(path) -> bool:
    """Байткод, который создаёт САМ python. -> bool.

    F-025. Это не часть managed-слоя и не правка владельца: файл появляется от любого запуска
    модуля из `.ai/managed/` без `-B`. Установщик это уже знал — `detect_drift` исключает
    `__pycache__`/`.pyc`/`.pyo` с 3.x и в комментарии описывает тот же инцидент («прогон на 3.9
    создавал __pycache__ внутри тестовой установки, и проверка рапортовала ДРИФТ»). А этот сканер —
    второй ответ на тот же вопрос — не исключал, и ответы разошлись.

    Цена расхождения замерена на живой дочке: `validate_ai_ops_child` (его гоняет CI ребёнка)
    краснел с «managed-слой изменён вручную» и советовал перенести правку в custom/-overlay —
    то есть кит обвинял владельца в том, чего тот не делал, СВОИМИ артефактами. Ложный красный
    в чужом CI для продукта про «зелёное значит проверенное».
    """
    p = Path(path)
    return "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo")


def content_files(root):
    files = []
    for p in sorted(root.rglob("*")):
        if p.is_dir():
            continue
        if p.name in EXCLUDE or p.name == ".gitkeep":
            continue
        if is_interpreter_artifact(p):
            continue
        files.append(p)
    return files


def compute(root):
    return {p.relative_to(root).as_posix(): sha256(p) for p in content_files(root)}


def generate(root):
    sums = compute(root)
    doc = {"schema_version": 1, "algorithm": ALGO, "managed_root": str(root.name), "files": sums}
    (root / CHECKSUMS_NAME).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"OK: записаны контрольные суммы для {len(sums)} managed-файлов -> {root / CHECKSUMS_NAME}")
    return 0


def verify(root):
    cs = root / CHECKSUMS_NAME
    if not cs.exists():
        print(f"ОШИБКА: нет {cs} — сначала generate.")
        return 1
    try:
        recorded = json.loads(cs.read_text(encoding="utf-8")).get("files", {})
    except json.JSONDecodeError as e:
        print(f"ОШИБКА: невалидный {CHECKSUMS_NAME}: {e}")
        return 1
    actual = compute(root)
    changed = [f for f in actual if f in recorded and actual[f] != recorded[f]]
    added = [f for f in actual if f not in recorded]
    removed = [f for f in recorded if f not in actual]
    if changed or added or removed:
        print(f"ОБНАРУЖЕНА ПРЯМАЯ ПРАВКА MANAGED-СЛОЯ (drift) в {root}:")
        for f in changed:
            print(f"  - изменён: {f}")
        for f in added:
            print(f"  - добавлен (не managed): {f}")
        for f in removed:
            print(f"  - удалён: {f}")
        print("Обновление parent->child должно остановиться; правку перенести в custom/-overlay.")
        return 1
    print(f"OK: managed-слой целостен ({len(actual)} файлов сверено с {CHECKSUMS_NAME}).")
    return 0


def release_drift(root, kit_root):
    """#1639: сверить managed-слой с файлами выпуска кита, а не с `.checksums.json` рядом с ним.

    Локальный `.checksums.json` лежит в том же слое, что проверяет: подменённый хук с пересчитанной
    суммой он не видит. Эталон — клон кита на теге `v<installed_version>` (его держит CI дочки), в той
    же проекции, в которой установщик кладёт файлы (`delivery_ops.managed_content`).
    -> list[str] расхождений | None, если эталона нет (проверка запущена из самой managed-копии).
    """
    root, kit_root = Path(root).resolve(), Path(kit_root).resolve()
    installer = kit_root / "installer"
    if kit_root == root or not (installer / "delivery_ops.py").is_file():
        return None
    sys.path.insert(0, str(installer))
    try:
        from delivery_ops import managed_content
    finally:
        sys.path.remove(str(installer))
    drift = []
    for rel, digest in compute(root).items():
        src = kit_root / rel
        if not src.is_file():
            drift.append(f"нет в выпуске: {rel}")
        elif hashlib.sha256(managed_content(rel, src.read_bytes())).hexdigest() != digest:
            drift.append(f"отличается от выпуска: {rel}")
    return drift


def verify_release(root, kit_root):
    drift = release_drift(root, kit_root)
    if drift is None:
        print(f"ПРОПУСК: эталона выпуска нет в {kit_root} — сверять не с чем.")
        return 0
    for line in drift:
        print(f"  - {line}")
    print("ОШИБКА: managed-слой не совпадает с выпуском кита." if drift else
          f"OK: managed-слой совпадает с выпуском кита ({kit_root}).")
    return 1 if drift else 0


def main(argv):
    mode = argv[1] if len(argv) > 1 else "verify"
    root = Path(argv[2]).resolve() if len(argv) > 2 else DEFAULT_ROOT
    if not root.exists():
        print(f"managed-root не найден: {root} — пропуск.")
        return 0
    if mode == "generate":
        return generate(root)
    if mode == "verify":
        return verify(root)
    if mode == "verify-release":
        return verify_release(root, Path(argv[3]).resolve() if len(argv) > 3 else Path(__file__).resolve().parents[2])
    print(f"неизвестный режим '{mode}' (ожидалось generate|verify|verify-release)")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

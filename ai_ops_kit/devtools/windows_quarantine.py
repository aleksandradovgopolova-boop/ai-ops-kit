"""Карантин нестабильных тестов на Windows — со сроком (#1641, ревью 4.15.0, R18).

Джоба `windows-team-hook` — обязательная проверка merge. Нестабильный тест не делает необязательной
всю платформу: он записывается в quality/windows-quarantine.yaml с причиной, задачей и сроком не
дальше MAX_DAYS. На Windows такой тест пропускается с названной причиной; истёкший, бессрочный или
неполный элемент — красный тест реестра.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parents[2]
REGISTRY = KIT / "quality" / "windows-quarantine.yaml"
MAX_DAYS = 30


def load(path=REGISTRY):
    """Элементы реестра. -> list[dict]."""
    return (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("tests") or []


def problems(entries, today, kit=KIT):
    """Что в реестре не так. -> list[str] (пусто — реестр годен)."""
    out = []
    for e in entries:
        name = e.get("test", "?")
        if not all(e.get(k) for k in ("test", "reason", "issue", "until")):
            out.append(f"{name}: нужны test, reason, issue, until")
            continue
        until = dt.date.fromisoformat(str(e["until"]))
        if until < today:
            out.append(f"{name}: срок карантина истёк {until} — почините тест или продлите с новой причиной")
        elif (until - today).days > MAX_DAYS:
            out.append(f"{name}: срок {until} дальше {MAX_DAYS} дней — карантин не бессрочный")
        if not (Path(kit) / str(e["test"]).split("::")[0]).is_file():
            out.append(f"{name}: файла теста нет")
    return out


def skip_reason(nodeid, platform, entries):
    """Причина пропуска теста или None. Карантин действует только на Windows."""
    if platform != "win32":
        return None
    entry = {str(e.get("test")): e for e in entries}.get(str(nodeid).replace("\\", "/"))
    if not entry:
        return None
    return f"карантин Windows до {entry['until']} (#{entry['issue']}): {entry['reason']}"

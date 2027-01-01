"""Закрытая проекция parent-пульта: числа и собственные публичные release receipts."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

from ai_ops_kit.shared.lifecycle_store import durable_write_json

PUBLIC_REPOSITORY = "aleksandradovgopolova-boop/ai-ops-kit"
SCOPE = "public-v1"


def _object(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    return value if type(value) is int and 0 <= value < 2**53 else None


def _count(value):
    return len(value) if isinstance(value, list) else None


def _numbers(value, keys):
    value = _object(value)
    return {key: _number(value.get(key)) for key in keys}


def project(data):
    """Новые/неизвестные поля не экспортируются. Детализация остаётся у владельца."""
    from ai_ops_kit.devtools import release_plan_public

    data = _object(data)
    metrics = _object(data.get("metrics"))
    field = _object(metrics.get("field_readout"))
    decisions = _object(data.get("decisions"))
    counts = (_numbers(data.get("public_metrics"), ("active_work", "open_issues", "owner_decisions",
              "team_decisions", "field_people", "field_projects")) if data.get("public_scope") == SCOPE else {
        "active_work": _count(data.get("work_now")), "open_issues": _count(data.get("issues")),
        "owner_decisions": _count(decisions.get("owner")), "team_decisions": _count(decisions.get("team")),
        "field_people": _number(field.get("people")), "field_projects": _number(field.get("repositories")),
    })
    safe = {
        "public_scope": SCOPE,
        "repo": {"owner": PUBLIC_REPOSITORY.split("/")[0], "name": PUBLIC_REPOSITORY.split("/")[1]},
        "product_name": "AI Ops Kit",
        "product_description": "Публичная сводка продукта. Детали задач и подключённых проектов не публикуются.",
        "version": data.get("version") if re.fullmatch(r"\d+\.\d+\.\d+", str(data.get("version"))) else None,
        "channel": data.get("channel") if data.get("channel") in ("stable", "qualification", "experimental") else None,
        "generated_at": data.get("generated_at") if re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)", str(data.get("generated_at"))) else None,
        "goals": _numbers(data.get("goals"), ("total", "achieved", "active", "paused")),
        "capability_map": _numbers(data.get("capability_map"),
                                  ("commands", "gates", "enforced", "advisory", "roles", "built_not_wired", "planned")),
        "discovery": _numbers(data.get("discovery"), ("evidence", "decisions", "requests", "experiments")),
        "public_metrics": counts,
        "release_plan": release_plan_public.project(data["release_plan"], repository=PUBLIC_REPOSITORY)
                        if isinstance(data.get("release_plan"), dict) else None,
    }
    return safe


def save_owner_snapshot(root: Path, data):
    """Снимок вне dashboard/ и Git-дерева; он не становится Pages artifact или source input."""
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "--absolute-git-dir"],
                            capture_output=True, text=True, check=True, timeout=10)
    metadata = Path(result.stdout.strip())
    if not metadata.is_absolute() or not metadata.is_dir():
        raise ValueError("private dashboard metadata unavailable")
    directory = metadata / "ai-ops"
    if directory.is_symlink():
        raise ValueError("private dashboard directory is not a directory")
    directory.mkdir(mode=0o700, exist_ok=True)
    os.chmod(directory, 0o700)
    target = directory / "owner-dashboard.json"
    if target.is_symlink():
        raise ValueError("private dashboard snapshot is not a regular file")
    saved = durable_write_json(target, data)
    if not saved.get("ok"):
        raise ValueError("private dashboard snapshot was not saved")
    os.chmod(target, 0o600)
    # Проверяем именно приватную копию, не заменяем её публичной проекцией.
    if json.loads(target.read_text(encoding="utf-8")) != data:
        raise ValueError("private dashboard snapshot mismatch")
    return target

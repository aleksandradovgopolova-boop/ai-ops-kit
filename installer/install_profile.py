"""Профиль установки: полный (по умолчанию) или минимальный — правила и хуки (#1644, ревью 4.15.0, R14).

ПОВОД — ЗАМЕР. В репозиторий из двух файлов `setup` клал 828 файлов и 12 workflow: след установки —
главное, что пользователь платит за слой, он отпугивает при первой установке и тормозит CI дочки.

МИНИМАЛЬНЫЙ ПРОФИЛЬ (`install_profile: minimal` в .ai-ops.yaml, `ai-ops setup --minimal`):
  * правила, схемы, реестры и runtime-шаблоны — то, что читают агент и проверки;
  * код кита — ТОЛЬКО замыкание импортов точек входа слоя: lint-хук, doctor и его валидаторы.
    Замыкание считается по коду при каждой поставке, а не списком руками — список отстал бы от кода;
  * без CI-workflow: они включаются владельцем (`ci_workflows: true`) и следующим `./ai-ops update`;
  * без движка (план, исполнение, первый час) и его команд в `.claude/commands`.
Полный профиль не меняется: поле отсутствует — ставится всё, как раньше.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

import yaml

PROFILES = ("full", "minimal")
ENV = "AI_OPS_INSTALL_PROFILE"
# Точки входа слоя в минимальном профиле. Валидаторы — те, что зовёт doctor дочки процессом.
ENTRYPOINTS = (
    "templates/runtime/lint_hook.py",
    "ai_ops_kit/lifecycle/child_doctor.py",
    "ai_ops_kit/validation/ai_managed_checksums.py",
    "ai_ops_kit/validation/validate_ai_ops_child.py",
    "ai_ops_kit/validation/validate_child_config_filled.py",
    # Смоук обновления (managed_state.SMOKE_CHECKS) исполняет валидаторы кита на зависимостях ИЗ
    # managed дочки: без их замыкания минимальный профиль откатывал бы каждое обновление.
    "ai_ops_kit/validation/validate_ai_first_registry.py",
    "ai_ops_kit/validation/validate_ai_first_providers.py",
    "ai_ops_kit/validation/validate_ai_first_workflows.py",
)
# Командная сессия (`standard.team_session: required`) приносит свои хуки — и их код.
TEAM_SESSION_ENTRYPOINTS = ("templates/runtime/team_hook.py",)
# Не-код, который читают правила, хуки и проверки. Код ai_ops_kit сюда не входит — только замыкание.
ASSETS = ("rules/", "schemas/", "registry/", "config/", "manifest/", "standards/", "security/",
          "context/", "templates/runtime/", "templates/lint/profiles.yaml", "quality/", "VERSION", "LICENSE")


def read(root) -> str:
    """Профиль дочки: поле .ai-ops.yaml, иначе переменная установки, иначе `full`."""
    cfg = Path(root) / ".ai-ops.yaml"
    value = None
    if cfg.is_file():
        try:
            value = (yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}).get("install_profile")
        except (OSError, yaml.YAMLError):
            value = None
    value = str(value or os.environ.get(ENV) or "full").strip().lower()
    if value not in PROFILES:
        raise ValueError(f"install_profile '{value}' вне словаря {list(PROFILES)}")
    return value


def _config(root) -> dict:
    try:
        return yaml.safe_load((Path(root) / ".ai-ops.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


def entrypoints(root) -> tuple:
    """Точки входа слоя для дочки: хуки командной сессии — только если она включена."""
    team = str((_config(root).get("standard") or {}).get("team_session") or "").lower() == "required"
    return ENTRYPOINTS + (TEAM_SESSION_ENTRYPOINTS if team else ())


def workflows_enabled(root) -> bool:
    """Ставить ли CI-workflow: в полном профиле — да; в минимальном — только по выбору владельца."""
    return read(root) == "full" or _config(root).get("ci_workflows") is True


def _module_file(pkg: Path, name: str):
    for cand in (pkg / (name.replace(".", "/") + ".py"), pkg / name.replace(".", "/") / "__init__.py"):
        if cand.is_file():
            return cand
    return None


def _imports(path: Path) -> set:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found |= {node.module} | {f"{node.module}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and node.value.startswith("ai_ops_kit.") and " " not in node.value:
            found.add(node.value)                       # importlib.import_module("ai_ops_kit.…")
    return {name for name in found if name.split(".")[0] == "ai_ops_kit"}


def code_closure(pkg, starts=ENTRYPOINTS) -> set:
    """Относительные пути кода, достижимые импортами из точек входа (с __init__ пакетов). -> set."""
    pkg = Path(pkg)
    seen, stack = set(), [pkg / e for e in starts if (pkg / e).is_file()]
    while stack:
        path = stack.pop()
        if path in seen:
            continue
        seen.add(path)
        for name in _imports(path):
            target = _module_file(pkg, name)
            if target is not None and target not in seen:
                stack.append(target)
    rels = {p.relative_to(pkg).as_posix() for p in seen}
    for rel in list(rels):                              # пакет импортируется вместе с __init__
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            init = "/".join(parts[:i]) + "/__init__.py"
            if (pkg / init).is_file():
                rels.add(init)
    return rels


def lint_hook_files(pkg, root) -> set:
    """Default-on hook is a layer promise even when its owning packages are not selected."""
    from lint_hook_setup import lint_hook_enabled
    return (code_closure(pkg, ("templates/runtime/lint_hook.py",)) | {"templates/lint/profiles.yaml"}
            if lint_hook_enabled(root) else set())


def select(pairs, pkg, root) -> list:
    """Отфильтровать managed-набор по профилю дочки. Полный профиль — без изменений."""
    if read(root) == "full":
        return pairs
    code = code_closure(pkg, entrypoints(root))
    return [(src, rel) for (src, rel) in pairs
            if rel in code or (not rel.endswith(".py") or not rel.startswith("ai_ops_kit/"))
            and any(rel == a or rel.startswith(a) for a in ASSETS)]

#!/usr/bin/env python3
"""ui_evidence_collect.py (v3.7 UI-CI, подтянуто в v3.6.8) — сбор РЕАЛЬНОГО UI-evidence на точном SHA.

StorybookPolicy: UI-evidence (.ai/ui-evidence/{interaction,a11y,visual,design-system}.json) производит
UI-CI child-репо, а pipeline читает его на committed_sha. Раньше коллектора не было (только
implementation_verification build/lint/test). Здесь — оркестратор:

  1. детект UI-стека:
     - npm/storybook: package.json со скриптом `ui-evidence` или storybook-зависимостью;
     - static-html: `.ai/repository-profile.yaml` + локальные браузерные проверки без package.json
       (пример: dashboard-kit). Для этого профиля npm не запускается — импортируется доверенный
       отчёт child (`.ai/ui-evidence/browser-checks.json` или interaction.json), если он есть;
  2. для npm-стека: `npm ci` + `npm run ui-evidence` (vitest / axe / storybook test-runner);
  3. АВТОРИТЕТНАЯ запись `.ai/ui-evidence/meta.json{commit_sha, profile}` — SHA-binding контролирует
     KIT (не child), чтобы evidence гарантированно привязано к committed_sha прогона.

НИКАКОЙ фабрикации: если UI-CI не отработал (нет node/ошибка) и нет доверенного отчёта —
evidence не появляется, гейты честно `not_run`. Не-UI child (python) -> skipped.

Только stdlib. CLI: ui_evidence_collect.py <work_root> --sha SHA | --selftest
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

_TRUSTED_STATIC_REPORTS = (
    "browser-checks.json",
    "interaction.json",
    "download-content.json",
)


def is_storybook_stack(root) -> bool:
    pj = Path(root) / "package.json"
    if not pj.exists():
        return False
    try:
        d = json.loads(pj.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    scripts = d.get("scripts", {}) or {}
    deps = {**(d.get("dependencies", {}) or {}), **(d.get("devDependencies", {}) or {})}
    return "ui-evidence" in scripts or any("storybook" in str(k) for k in deps)


def is_static_html_ui(root) -> bool:
    """Статический HTML/JS с собственными браузерными проверками (без Storybook/npm UI-CI).

    Профиль должен быть объявлен в `.ai/repository-profile.yaml` (kind=repository-profile) и
    иметь хотя бы один сигнал: корневой *.html + tools/check*.mjs|py, либо явный ui_evidence.profile.
    Без профиля «голый» HTML не считаем UI-стеком кита — иначе ложные срабатывания.
    """
    root = Path(root)
    profile_path = root / ".ai" / "repository-profile.yaml"
    if not profile_path.is_file():
        return False
    try:
        text = profile_path.read_text(encoding="utf-8")
    except OSError:
        return False
    if "kind: repository-profile" not in text and "kind:repository-profile" not in text:
        return False
    if "ui_evidence:" in text and "static-html" in text:
        return True
    has_html = any(root.glob("*.html"))
    tools = root / "tools"
    has_browser_check = tools.is_dir() and (
        any(tools.glob("check*.mjs")) or any(tools.glob("check*.py"))
        or (tools / "browser-harness.mjs").is_file()
    )
    return has_html and has_browser_check


def is_ui_stack(root) -> bool:
    return is_storybook_stack(root) or is_static_html_ui(root)


def detect_ui_profile(root) -> str | None:
    if is_storybook_stack(root):
        return "storybook"
    if is_static_html_ui(root):
        return "static-html"
    return None


def write_meta(root, commit_sha, profile: str | None = None) -> Path:
    """АВТОРИТЕТНАЯ мета: commit_sha от KIT (не от child) -> exact-revision binding для evidence_for_gate."""
    ed = Path(root) / ".ai" / "ui-evidence"
    ed.mkdir(parents=True, exist_ok=True)
    p = ed / "meta.json"
    payload = {"commit_sha": commit_sha, "collected_by": "ui_evidence_collect"}
    if profile:
        payload["profile"] = profile
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _import_static_reports(root: Path) -> list[str]:
    """Доверенный импорт уже собранных child-отчётов; не запускает браузер и не фабрикует PASS."""
    ed = root / ".ai" / "ui-evidence"
    found = []
    if not ed.is_dir():
        return found
    for name in _TRUSTED_STATIC_REPORTS:
        p = ed / name
        if p.is_file():
            found.append(str(p.relative_to(root)))
    return found


def collect(work_root, commit_sha, run_npm=True, timeout=600, install_deps=True) -> dict:
    """Собрать UI-evidence на committed_sha. UI-стек обязателен; иначе skipped (no-op для python child)."""
    root = Path(work_root)
    profile = detect_ui_profile(root)
    if not profile:
        return {"skipped": True, "reason": "не UI-стек (нет storybook/ui-evidence и нет static-html профиля)"}
    if not commit_sha:
        return {"skipped": True, "reason": "нет commit_sha — не привязать evidence к ревизии"}
    ran, errors = [], []
    imported: list[str] = []

    if profile == "static-html":
        imported = _import_static_reports(root)
        if imported:
            ran.append("import-static-reports")
        else:
            # Честный skip содержимого: meta всё равно пишем для привязки ревизии, но без отчётов
            # гейты увидят not_run. Не запускаем тяжёлый tools/check.py отсюда — это право дочки.
            errors.append("нет доверенного отчёта в .ai/ui-evidence/ (browser-checks|interaction|download-content)")
    elif run_npm:
        import shutil
        if not shutil.which("npm"):
            return {"skipped": True, "reason": "npm недоступен — UI-CI не запущен (evidence not_run)"}
        try:
            if not (root / "node_modules").is_dir():   # worktree свежий: node_modules gitignore'н
                if not install_deps:
                    return {"skipped": True, "reason": "зависимости UI не установлены; локальная переоценка не выполняет npm ci"}
                subprocess.run(["npm", "ci"], cwd=str(root), capture_output=True, timeout=timeout, check=True)
                ran.append("npm ci")
            subprocess.run(["npm", "run", "ui-evidence"], cwd=str(root),
                           capture_output=True, timeout=timeout, check=True)
            ran.append("npm run ui-evidence")
        except (subprocess.SubprocessError, OSError) as e:
            errors.append(f"{type(e).__name__}: {str(e)[:160]}")

    meta = write_meta(root, commit_sha, profile=profile)
    return {"skipped": False, "commit_sha": commit_sha, "profile": profile, "ran": ran,
            "errors": errors, "imported": imported,
            "meta": str(meta.relative_to(root))}


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 1

    def _opt(n, d=None):
        return argv[argv.index(n) + 1] if n in argv else d
    res = collect(args[0], _opt("--sha"))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

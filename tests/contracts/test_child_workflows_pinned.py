"""Workflow, которые кит ставит в дочку, закрепляют действия хешем коммита и не дают запись всему workflow.

Поле 4.18.0: ai-ops-cockpit держит собственный контракт цепочки поставки (действия — по SHA,
глобальный токен — только чтение). Новый шаблон `ai-ops-release.yml` пришёл с `actions/checkout@v4`
и `contents: write` на весь workflow, и проверки дочки покраснели на обновлении кита. Тег вроде
`@v4` двигается, хеш — нет: кит не должен приносить в проект код, который может подмениться.

Тест СТРУКТУРНЫЙ намеренно: он утверждает форму шаблонов, продуктовый код не исполняет.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.contract]

PKG = Path(__file__).resolve().parents[2]
TEMPLATES = sorted(p for p in (PKG / "templates").rglob("*.y*ml")
                   if re.search(r"^jobs:", p.read_text(encoding="utf-8"), re.M))
PINNED = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")


def test_templates_are_found():
    assert any(p.name == "ai-ops-release.yml" for p in TEMPLATES), [p.name for p in TEMPLATES]


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: str(p.relative_to(PKG)))
def test_actions_are_pinned_by_commit(path):
    text = path.read_text(encoding="utf-8")
    loose = [u for u in re.findall(r"^\s*-?\s*uses:\s*(\S+)", text, re.M)
             if not u.startswith("./") and not PINNED.match(u)]
    assert not loose, f"{path.name}: действия без хеша коммита: {loose}"


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: str(p.relative_to(PKG)))
def test_workflow_level_token_never_writes(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    perms = data.get("permissions")
    if perms is None or isinstance(perms, str):
        assert perms in (None, "read-all", "{}"), f"{path.name}: permissions: {perms}"
        return
    writes = [k for k, v in perms.items() if v == "write"]
    assert not writes, f"{path.name}: запись на весь workflow ({writes}) — выдайте её джобе, которой она нужна"


def test_secret_scan_does_not_flag_kit_checksums():
    """gitleaks в дочке не принимает суммы файлов кита за ключи (поле 4.18.0: ai-ops-cockpit, 8 ложных).

    Без своего `.gitleaks.toml` у проекта шаблон собирает настройку: правила по умолчанию +
    исключение ровно `.ai/managed/.checksums.json`. Чужой файл не исключается.
    """
    import tomllib

    wf = yaml.safe_load((PKG / "templates" / "ci" / "ai-ops-secret-scan.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["gitleaks"]["steps"]
    cfg_step = next(i for i, s in enumerate(steps) if "GITLEAKS_CONFIG" in s.get("run", ""))
    scan_step = next(i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("gitleaks/"))
    assert cfg_step < scan_step
    run = steps[cfg_step]["run"]
    assert "if [ -f .gitleaks.toml ]" in run, "свой .gitleaks.toml проекта не перезаписывается"
    toml_text = run.split("<<'TOML'\n", 1)[1].split("\nTOML\n", 1)[0]
    cfg = tomllib.loads(toml_text)
    assert cfg["extend"] == {"useDefault": True}
    (pattern,) = cfg["allowlist"]["paths"]
    assert re.search(pattern, ".ai/managed/.checksums.json")
    for other in (".ai/managed/ai_ops_kit/shared/secret_formats.py", "src/.ai/managed/.checksums.json",
                  ".ai/managed/.checksums.json.bak", "config/secrets.json"):
        assert not re.search(pattern, other), other

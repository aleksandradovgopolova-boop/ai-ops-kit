#!/usr/bin/env python3
"""Тесты инсталлятора `installer/ai_ops.py` — разделение поставки в дочку.

Разрез монолита tests/unit/test_installer.py; общая инфраструктура — в `_installer_helpers.py`.
"""

import ast
import importlib.util
import sys
from pathlib import Path

import pytest
import yaml


KIT = Path(__file__).resolve().parents[2]
INSTALLER = KIT / "installer" / "ai_ops.py"

pytestmark = pytest.mark.unit


def _load_installer():
    """Импортировать installer/ai_ops.py как модуль (он не пакет — грузим по пути)."""
    spec = importlib.util.spec_from_file_location("installer_ai_ops_under_test", INSTALLER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ai_ops():
    return _load_installer()


# ---------------------------------------------------------------- разделение поставки

def test_delivery_contains_full_engine_closure(installed, ai_ops):
    """fail-closed для разделения поставки: рантайм-замыкание движка целиком в child.

    Источник истины — ENGINE_CLOSURE из ai_ops_kit/validation/validate_standalone_engine.py: если
    из поставки выпадет файл движка, тест падает здесь, а не у пользователя в проде."""
    sys.path.insert(0, str(KIT / "validation"))
    try:
        import validate_standalone_engine as vse
    finally:
        sys.path.pop(0)
    managed = installed / ".ai" / "managed"
    missing = [rel for rel in vse.ENGINE_CLOSURE if not (managed / rel).is_file()]
    assert not missing, f"из поставки выпали файлы движка: {missing}"


def test_delivery_contains_runtime_validators(installed, ai_ops):
    """Валидаторы, которые движок вызывает в child (гейты, отчёт), обязаны доехать."""
    managed = installed / ".ai" / "managed"
    missing = [name for name in sorted(ai_ops.RUNTIME_VALIDATORS)
               if not (managed / "ai_ops_kit" / "validation" / f"{name}.py").is_file()]
    assert not missing, f"из поставки выпали рантайм-валидаторы: {missing}"


def test_delivery_contains_bootstrap_for_every_shipped_importer(installed):
    """Уехал модуль с `import _bootstrap` — обязан уехать и сам _bootstrap (v3.31.1).

    Белый список поставки перечисляет ВАЛИДАТОРЫ, а `_bootstrap` — их загрузчик путей, и по
    имени на валидатор не похож. В v3.31.0 из-за этого в child уехали валидаторы, умирающие
    на первой строке: `ModuleNotFoundError: No module named '_bootstrap'`. Проверка привязана
    к факту импорта, а не к списку имён.

    v4.0: плоский слой `tools/` снят — единственный каталог, ИЗ КОТОРОГО запускают скрипты
    напрямую, это `ai_ops_kit/validation/` (валидаторы; там sys.path[0] — сам каталог, и
    `_bootstrap` обязан лежать рядом). Остальные модули пакета зовутся `-m ai_ops_kit...`, корень
    кладёт запускающий, копия загрузчика в каждом пакете не нужна.
    """
    managed = installed / ".ai" / "managed"
    missing = []
    for d in ("ai_ops_kit/validation",):
        for f in sorted((managed / d).glob("*.py")):
            if f.name == "_bootstrap.py":
                continue
            if "import _bootstrap" in f.read_text(encoding="utf-8"):
                if not (f.parent / "_bootstrap.py").is_file():
                    missing.append(f.relative_to(managed).as_posix())
    assert not missing, (
        "в поставке есть точки входа, импортирующие _bootstrap, которого рядом нет — "
        f"в child они падают на первой строке: {missing[:8]}")


def test_delivery_excludes_kit_development_assets(installed):
    """Ассеты РАЗРАБОТКИ КИТА не едут в child-репозиторий (P2-7)."""
    managed = installed / ".ai" / "managed"
    assert not (managed / "qualification").exists(), \
        "пакет квалификации движка (данные разработки кита) уехал в child"
    assert not (managed / "containers").exists(), \
        "эталонный контейнер кита уехал в child"
    # v4.0: dev-инструменты живут в ai_ops_kit/devtools/ (весь каталог исключён из поставки,
    # DEV_ONLY); плоского tools/ больше нет.
    assert not (managed / "ai_ops_kit" / "devtools").exists(), \
        "каталог разработки ai_ops_kit/devtools/ уехал в child"
    for parent_only in ("ai_ops_kit/security/security_review_cascade.py",
                        "registry/enforcement-inventory.yaml", "schemas/model-bench-result.schema.json",
                        "schemas/promotion-qualification-plan.schema.json"):
        assert not (managed / parent_only).exists(), f"ассет квалификации кита уехал в child: {parent_only}"
    for dev_val in ("validate_package_boundaries.py", "validate_qualification.py",
                    "validate_release_claims.py", "validate_container_assets.py"):
        assert not (managed / "ai_ops_kit" / "validation" / dev_val).exists(), \
            f"валидатор внутренних инвариантов кита {dev_val} в поставке"


def test_communication_adapter_reaches_claude_md(installed):
    """Находка ревью: политика коммуникации объявляла адаптер `claude-code-memory` («Claude Code
    подхватывает его автоматически») и обещание «правьте политику и перегенерируйте» — при этом
    ни одна строка кода блок не доставляла и не генерировала. Он доезжал статическим шаблоном в
    managed-слой, а в CLAUDE.md не попадал никогда."""
    md = installed / "CLAUDE.md"
    assert md.is_file(), "CLAUDE.md не создан — адаптер политики коммуникации не доехал"
    text = md.read_text(encoding="utf-8")
    assert "AI-OPS-COMMUNICATION-POLICY" in text          # блок помечен маркерами
    assert "product" in text                              # уровень по умолчанию назван


def test_communication_adapter_is_idempotent_and_keeps_user_text(installed, ai_ops):
    """Повторная установка не дублирует блок и не трогает текст ВНЕ маркеров."""
    md = installed / "CLAUDE.md"
    md.write_text("# Мои правила\n\nНе трогать это.\n\n" + md.read_text(encoding="utf-8"),
                  encoding="utf-8")
    ai_ops._install_communication_adapter(installed)
    text = md.read_text(encoding="utf-8")
    assert text.count(ai_ops.COMM_MARK_BEGIN) == 1, "блок продублирован"
    assert text.count(ai_ops.COMM_MARK_END) == 1
    assert "Не трогать это." in text, "текст пользователя вне маркеров затронут"


def test_release_prose_does_not_ship_but_the_channel_does(installed, ai_ops):
    """ЗАМЕР 20.08.2026 (`release-claims-stays-in-the-kit`) — доказано на НАСТОЯЩЕЙ установке.

    `registry/release-claims.yaml` весил 82 214 Б и ехал в каждую дочку; 61 336 Б (75%) — ключ
    `patch_note`, одна строка релизной прозы на 37 080 символов, которую в дочке не читает НИКТО:
    единственный потребитель `validate_release_claims` не входит в RUNTIME_VALIDATORS.

    ПАРА, А НЕ ПОЛОВИНА. Проза НЕ доехала — и при этом доехало то, что дочка ЧИТАЕТ: ключ `channel`,
    по которому `package_channel` отвечает, заработал ли пакет запрошенный канал. Первоначальный
    замер аудита («файл кодом в дочке не читается») этим и опровергнут — поэтому уехал балласт, а не
    файл.
    """
    managed = installed / ".ai" / "managed"
    assert not (managed / "registry" / "release-notes.yaml").exists(), (
        "релизная проза доехала до дочки — 61 КБ, которые там никто не читает")
    claims = managed / "registry" / "release-claims.yaml"
    assert claims.is_file(), "claims не доехал — сломан ответ про канал обновлений"
    doc = yaml.safe_load(claims.read_text(encoding="utf-8"))
    assert "patch_note" not in doc, f"проза всё ещё в поставленном claims: {len(str(doc['patch_note']))} симв."
    assert doc.get("channel"), "в поставленном claims нет канала — `package_channel` вернёт «не знаю»"


def test_the_channel_answer_still_works_in_the_child(installed, ai_ops):
    """ШОВ: тот единственный ключ, ради которого файл остался в поставке, обязан ЧИТАТЬСЯ оттуда.

    Проверяется не наличие строки, а ответ функции, которую зовут `init`/`update`/`doctor`."""
    ch = ai_ops.package_channel(installed / ".ai" / "managed")
    assert ch in ai_ops.CHANNEL_ORDER, (
        f"канал пакета из поставки не прочитался ({ch!r}) — а «не прочитали» кит обязан отличать от "
        f"честно объявленного слабого канала")
    gap = ai_ops.channel_gap(installed / ".ai" / "managed")
    assert gap["satisfied"] is not None, f"досягаемость канала стала «не знаю»: {gap}"


def test_managed_set_excludes_are_declared_not_implicit(ai_ops):
    """Честность декларации: исключения из поставки — явный список, а не побочный эффект."""
    assert ai_ops.DEV_ONLY_PREFIXES, "список dev-only префиксов пуст"
    pairs = ai_ops.managed_set()
    rels = {rel for _, rel in pairs}
    assert not any(r.startswith("qualification/") for r in rels)
    assert not any(r.startswith("containers/") for r in rels)
    # Отдельные файлы исключаются тем же правилом, что каталоги: явным списком, а не побочно.
    assert ai_ops.DEV_ONLY_FILES, "список dev-only файлов пуст"
    assert not (rels & ai_ops.DEV_ONLY_FILES), \
        f"объявленное исключение всё равно едет в дочку: {rels & ai_ops.DEV_ONLY_FILES}"
    assert "ai_ops_kit/engine/ai_ops_run.py" in rels
    assert "ai_ops_kit/shared/ai_route.py" in rels


def test_delivered_engine_does_not_import_undelivered_validators(installed):
    """Что поставка ЗОВЁТ, то она обязана и СОДЕРЖАТЬ (F-033, поле 15.08.2026).

    Белый список `RUNTIME_VALIDATORS` — память автора, а не проверяемый факт. Цена этого уже
    заплачена: `validate_acceptance_result` (механизм против ложного green, построенный 14.08 и
    починенный 15.08) в дочке падал `ImportError` и не исполнялся НИКОГДА, потому что имя в список
    не внесли. Механизм был зелёным в ките и отсутствующим у владельца.

    Проверка идёт по УСТАНОВЛЕННОЙ копии, а не по репозиторию кита, — иначе она снова мерила бы кит.
    Из этого свойство получается бесплатно: `devtools/` в дочку не едет, поэтому его импорты сюда и
    не попадают, а исключать их вручную не нужно.
    """
    managed = installed / ".ai" / "managed"
    delivered = {p.stem for p in (managed / "ai_ops_kit" / "validation").glob("*.py")}
    assert delivered, "в поставке нет ни одного валидатора — измерять нечего"

    wanted = {}
    for py in sorted(managed.rglob("*.py")):
        rel = py.relative_to(managed).as_posix()
        if rel.startswith("ai_ops_kit/validation/"):
            continue                     # валидатор, зовущий валидатора, — их внутреннее дело
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="ignore"), filename=rel)
        except SyntaxError:               # синтаксис поставки стережёт отдельная проверка
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith(
                    "ai_ops_kit.validation"):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name.rsplit(".", 1)[-1] for a in node.names
                         if a.name.startswith("validate_")]
            for n in names:
                if n.startswith("validate_") or n == "ai_managed_checksums":
                    wanted.setdefault(n, rel)

    missing = {n: where for n, where in sorted(wanted.items()) if n not in delivered}
    assert not missing, (
        "поставка зовёт валидаторы, которых в ней нет — механизм будет падать ImportError "
        "у владельца: " + "; ".join(f"{n} (из {w})" for n, w in missing.items()))


def test_quality_projection_runs_receipt_without_execution(tmp_path, ai_ops):
    """Реальный выбор пакетов, не имитация отсутствующего импорта."""
    import ambient

    child = tmp_path / "child"
    child.mkdir()
    cfg = child / ".ai-ops.yaml"
    config = "install_profile: full\npackages: [ai-ops-core, ai-ops-quality]\n"
    cfg.write_text(config, encoding="utf-8")
    managed = child / ".ai/managed"
    pairs = ai_ops.managed_set(child)
    cfg.write_text(config + "standard: {lint_hook: off}\n", encoding="utf-8")
    assert {rel for _, rel in pairs} - {rel for _, rel in ai_ops.managed_set(child)} == {
        "templates/runtime/lint_hook.py", "templates/lint/profiles.yaml"}
    cfg.write_text(config, encoding="utf-8")
    for source, rel in pairs:
        target = managed / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        ai_ops.copy_managed_file(source, target, rel)
    assert not (managed / "ai_ops_kit/shared/lifecycle_store.py").exists()
    assert not (managed / "ai_ops_kit/shared/generate_artifacts.py").exists()
    ai_ops.write_checksums(managed)
    cli = managed / "ai_ops_kit/cli/ai_ops_cli.py"
    before = set(child.rglob("*"))
    for args in (["status", child], ["plan", child, "Проверить"], ["run", child, "Проверить"],
                 ["do", child, "Проверить"], ["resume", child, "wi-test"],
                 ["preview", child, "plan", "Проверить"], ["preview", "plan", "Проверить", child]):
        refused = ambient.run(["-B", cli, *args, "--execute", "--json"], child, tmp_path)
        assert refused.returncode == 2, refused.stdout + refused.stderr
        assert "ai-ops-execution" in refused.stderr and "./ai-ops update" in refused.stderr
        assert "Traceback" not in refused.stderr and not refused.stdout
    assert set(child.rglob("*")) == before, "отказ не должен создавать следы работы"
    code = r"""
import importlib.util
import runpy
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

managed = Path(sys.argv[1])
sys.path.insert(0, str(managed))
from ai_ops_kit.validation.ai_managed_checksums import verify
assert verify(managed) == 0
hook = runpy.run_path(str(managed / "templates/runtime/lint_hook.py"))
modules = hook["_kit"](managed.parent.parent)
assert modules and all(Path(m.__file__).is_relative_to(managed) for m in modules)
assert modules[0].read_template("eslint")
from ai_ops_kit.gates import evidence_collector as ec
assert Path(ec.__file__).is_relative_to(managed)
assert importlib.util.find_spec("ai_ops_kit.shared.lifecycle_store") is None
root = Path(sys.argv[2])
calls = []
def execute(action, cwd, policy):
    result = subprocess.run([sys.executable, "-c", action["command"]], cwd=cwd)
    calls.append(result.returncode)
    return {"allowed": True, "ok": result.returncode == 0, "exit_code": result.returncode}
policy = SimpleNamespace(decide=lambda action: {"allow": True})
broker = SimpleNamespace(execute=execute)
context = lambda: {"complete": True, "toolchain": "1"*64, "dependencies": "2"*64, "environment": "3"*64}
def check(command, path=root):
    return ec._execute_with_receipt(path, policy, broker, "test", command, {}, context)
ev, first = check("pass")
assert ev["ok"] and first["status"] == "PASS" and not first["reused"]
assert json.loads(Path(first["source"]).read_text())["status"] == "PASS"
ev, second = check("pass")
assert ev["ok"] and second["reused"] and calls == [0]
ev, failed = check("raise SystemExit(7)")
assert not ev["ok"] and failed["status"] == "FAIL" and calls == [0, 7]
blocked = root / "blocked"
blocked.mkdir()
(blocked / ".ai/runtime").mkdir(parents=True)
(blocked / ".ai/runtime/verification").touch()
try:
    check("pass", blocked)
except OSError:
    pass
else:
    raise AssertionError("failed durable write may not yield PASS")
assert "ai_ops_kit.shared.lifecycle_store" not in sys.modules

# The quality documentation gate reads real Git evidence, not execution internals.
from ai_ops_kit.gates import gate_runners
root /= "documentation"
root.mkdir()
def git(*args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Test",
                    "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false",
                    *args], check=True, capture_output=True)
def commit():
    git("add", "-A")
    git("commit", "-qm", "test")
git("init", "-q")
status, checks, provided = gate_runners._documentation_updated_run(root)
assert status == "warn" and not provided
assert {"id": "diff_base_available", "status": "warn"} in checks
(root / "pyproject.toml").write_text('changelog_fragments_dir = "newsfragments"\n')
(root / "src.py").write_text("x = 1\n")
commit()
(root / "src.py").write_text("x = 2\n")
commit()
status, checks, provided = gate_runners._documentation_updated_run(root)
assert status == "warn" and not provided
assert {"id": "docs_touched", "status": "fail"} in checks
(root / "README.md").write_text("Documentation\n")
(root / "newsfragments").mkdir()
(root / "newsfragments/change.fix.md").write_text("Release note\n")
commit()
status, checks, provided = gate_runners._documentation_updated_run(root)
assert status == "pass" and all(c["status"] == "pass" for c in checks)
assert sorted(provided) == ["docs_updated_or_explicit_none", "release_notes_entry"]
from ai_ops_kit.gates import documentation_evidence, regression_evidence
from ai_ops_kit.shared import gitio
assert all(Path(m.__file__).is_relative_to(managed)
           for m in (gate_runners, documentation_evidence, regression_evidence, gitio))
assert "ai_ops_kit.shared.lifecycle_store" not in sys.modules
"""
    root = tmp_path / "product"
    root.mkdir()
    result = ambient.run(["-B", "-c", code, managed, root], tmp_path, tmp_path, timeout=30,
                         AI_OPS_DIFF_BASE="")
    assert result.returncode == 0, result.stdout + result.stderr

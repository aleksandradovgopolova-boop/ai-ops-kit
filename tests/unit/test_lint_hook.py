"""Хук линта дочки (`templates/runtime/lint_hook.py`): правка агента проверяется линтером проекта.

Работа `lint-runs-at-edit-and-in-child-ci` (#1183). Три обязательных теста на capability:
  * positive     — нарушение в правке -> код 2 и сообщение линтера агенту; чистая правка -> 0 молча;
  * fail-closed  — проверить нечем (нет линтера, нет команды, линтер упал) -> 0 и строка «НЕ
                   проверена», а не молчаливый «пройдено» и не блокировка сессии;
  * side-effect  — линтер зовётся ТОЛЬКО на изменённом файле и НЕ зовётся вне дочки, на служебных
                   путях и при опт-ауте (фальшивый линтер пишет журнал вызовов).

Линтеры фальшивые (sh-скрипты в tmp_path): тест проверяет проводку хука, а не ruff/eslint.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]
HOOK = KIT / "templates" / "runtime" / "lint_hook.py"

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def lh():
    spec = importlib.util.spec_from_file_location("_lint_hook_under_test", HOOK)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    # Без байткода: `templates/**` едет в поставку целиком, `.pyc` рядом с хуком стал бы её частью.
    saved, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = saved
    return mod


# Фальшивый линтер: пишет свои аргументы в журнал, падает кодом 1 на файле со словом BAD,
# кодом 2 — на слове CRASH (так ruff/eslint сообщают о сбое конфигурации, а не о нарушениях).
_FAKE = """#!/bin/sh
echo "$@" >> "{log}"
failed=0
for f in "$@"; do
  [ -f "$f" ] || continue
  if grep -q CRASH "$f" 2>/dev/null; then echo "config error: boom" >&2; exit 2; fi
  if grep -q BAD "$f" 2>/dev/null; then
    i=0; while [ $i -lt {lines} ]; do echo "$f:$i:1: E001 плохое имя"; i=$((i+1)); done
    failed=1
  fi
done
exit $failed
"""


# Тот же фальшивый линтер для Windows (#1641): sh-скрипт с shebang CreateProcess не исполняет
# (WinError 193), поэтому логика живёт в python-файле, а исполняемым становится `.cmd`-шим —
# ровно так npm кладёт `<tool>.cmd` рядом с sh-скриптом в `node_modules/.bin`.
_FAKE_PY = """import sys
from pathlib import Path
for stream in (sys.stdout, sys.stderr):   # как настоящие ruff/eslint: вывод UTF-8, не локаль
    stream.reconfigure(encoding="utf-8")
args = sys.argv[1:]
with open({log!r}, "a", encoding="utf-8") as fh:
    fh.write(" ".join(args) + "\\n")
failed = 0
for a in args:
    p = Path(a)
    if not p.is_file():
        continue
    text = p.read_text(encoding="utf-8", errors="ignore")
    if "CRASH" in text:
        print("config error: boom", file=sys.stderr)
        sys.exit(2)
    if "BAD" in text:
        for i in range({lines}):
            print(f"{{a}}:{{i}}:1: E001 плохое имя")
        failed = 1
sys.exit(failed)
"""


def _fake_linter(path: Path, log: Path, lines: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        impl = path.with_name(path.name + "-impl.py")
        impl.write_text(_FAKE_PY.format(log=str(log), lines=lines), encoding="utf-8")
        shim = path.with_name(path.name + ".cmd")
        shim.write_text(f'@echo off\r\n"{sys.executable}" "%~dp0{impl.name}" %*\r\n'
                        f'exit /b %errorlevel%\r\n', encoding="utf-8")
        return shim
    path.write_text(_FAKE.format(log=log, lines=lines), encoding="utf-8")
    path.chmod(0o755)
    return path


def _profile(root: Path, stacks: list) -> None:
    (root / ".ai").mkdir(parents=True, exist_ok=True)
    (root / ".ai" / "repository-profile.yaml").write_text(
        json.dumps({"kind": "repository-profile", "stacks": stacks}), encoding="utf-8")  # JSON ⊂ YAML


@pytest.fixture
def py_child(tmp_path):
    """Python-дочка: профиль с `ruff check .` и фальшивый ruff в `.venv/bin`."""
    root = tmp_path / "child"
    (root / "src").mkdir(parents=True)
    _profile(root, [{"language": "python", "commands": {"lint": "ruff check ."}}])
    log = tmp_path / "calls.log"
    _fake_linter(root / ".venv" / "bin" / "ruff", log)
    return root, log


def _event(path: Path) -> dict:
    return {"tool_name": "Write", "tool_input": {"file_path": str(path)}}


def _calls(log: Path) -> list:
    return log.read_text(encoding="utf-8").splitlines() if log.is_file() else []


# ── positive ──────────────────────────────────────────────────────────────────────────────────────

def test_violation_exits_2_with_linter_message(lh, py_child):
    root, log = py_child
    f = root / "src" / "calc.py"
    f.write_text("BAD = 1\n", encoding="utf-8")
    code, err, out = lh.run_hook(_event(f), root)
    assert code == 2, "нарушение в правке обязано вернуться агенту кодом 2"
    assert "src/calc.py" in err and "E001 плохое имя" in err, err
    assert "ruff" in err and out == ""


def test_clean_file_exits_0_silently(lh, py_child):
    root, log = py_child
    f = root / "src" / "ok.py"
    f.write_text("x = 1\n", encoding="utf-8")
    assert lh.run_hook(_event(f), root) == (0, "", "")
    assert _calls(log), "линтер не позвали — «чисто» ничем не проверено"


def test_linter_sees_only_the_edited_file(lh, py_child):
    root, log = py_child
    f = root / "src" / "one.py"
    f.write_text("x = 1\n", encoding="utf-8")
    lh.run_hook(_event(f), root)
    (call,) = _calls(log)
    assert call.split() == ["check", "--force-exclude", "src/one.py"], call


def test_node_eslint_runs_on_the_file_via_local_bin(lh, tmp_path):
    root = tmp_path / "web"
    (root / "src").mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"scripts": {"lint": "eslint ."}}), encoding="utf-8")
    _profile(root, [{"language": "node", "commands": {"lint": "npm run lint"}}])
    log = tmp_path / "eslint.log"
    _fake_linter(root / "node_modules" / ".bin" / "eslint", log)
    f = root / "src" / "App.tsx"
    f.write_text("const BAD = 1\n", encoding="utf-8")
    code, err, _ = lh.run_hook(_event(f), root)
    assert code == 2 and "eslint" in err
    assert _calls(log) == ["src/App.tsx"]


def test_go_lints_only_the_package_of_the_file(lh, tmp_path):
    root = tmp_path / "svc"
    argv, cwd, why = lh.per_file_command(root, "internal/api/h.go", "go", "golangci-lint run")
    if argv is None:                       # на машине без golangci-lint — честная причина, не argv
        assert "не установлен" in why
    else:
        assert argv[1:] == ["run", "./internal/api"] and cwd == root


def test_long_output_is_capped(lh, tmp_path):
    root = tmp_path / "child"
    (root / "src").mkdir(parents=True)
    _profile(root, [{"language": "python", "commands": {"lint": "ruff check ."}}])
    _fake_linter(root / ".venv" / "bin" / "ruff", tmp_path / "l.log", lines=200)
    f = root / "src" / "big.py"
    f.write_text("BAD\n", encoding="utf-8")
    code, err, _ = lh.run_hook(_event(f), root)
    assert code == 2
    assert err.count("E001") <= lh.MAX_LINES and "всего строк: 200" in err
    assert len(err) < lh.MAX_CHARS + 500


def test_cli_entry_reads_stdin_like_claude_code(py_child):
    """Как зовёт Claude Code: JSON в stdin, код выхода и stderr процесса."""
    root, _ = py_child
    f = root / "src" / "cli.py"
    f.write_text("BAD\n", encoding="utf-8")
    # encoding: хук отвечает клиенту в UTF-8 независимо от локали (#1642) — читаем как клиент.
    r = subprocess.run([sys.executable, str(HOOK), "hook", "--root", str(root)],
                       input=json.dumps(_event(f)), capture_output=True, timeout=60,
                       encoding="utf-8", errors="replace")
    assert r.returncode == 2 and "src/cli.py" in r.stderr, (r.returncode, r.stderr)


# ── fail-closed: проверить нечем — не блокируем, но и не выдаём за пройденное ────────────────────

def _context(out: str) -> str:
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


def test_missing_linter_is_0_with_note_not_a_pass(lh, tmp_path, monkeypatch):
    root = tmp_path / "child"
    (root / "src").mkdir(parents=True)
    _profile(root, [{"language": "python", "commands": {"lint": "ruff check ."}}])
    empty = tmp_path / "emptybin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    f = root / "src" / "a.py"
    f.write_text("BAD\n", encoding="utf-8")
    code, err, out = lh.run_hook(_event(f), root)
    assert code == 0 and err == ""
    ctx = _context(out)
    assert "не установлен" in ctx and "НЕ проверена" in ctx, ctx


def test_no_lint_command_in_profile_is_named(lh, tmp_path):
    root = tmp_path / "child"
    (root / "src").mkdir(parents=True)
    _profile(root, [{"language": "python", "commands": {"lint": None}}])
    f = root / "src" / "a.py"
    f.write_text("x\n", encoding="utf-8")
    code, _, out = lh.run_hook(_event(f), root)
    assert code == 0 and "нет команды линта" in _context(out)


def test_no_profile_is_named(lh, tmp_path):
    root = tmp_path / "child"
    (root / "src").mkdir(parents=True)
    f = root / "src" / "a.py"
    f.write_text("x\n", encoding="utf-8")
    code, _, out = lh.run_hook(_event(f), root)
    assert code == 0 and "профиль" in _context(out)


def test_linter_crash_is_not_a_violation_and_not_a_pass(lh, py_child):
    root, _ = py_child
    f = root / "src" / "c.py"
    f.write_text("CRASH\n", encoding="utf-8")
    code, err, out = lh.run_hook(_event(f), root)
    assert code == 0 and err == ""
    assert "не отработал (код 2" in _context(out)


def test_whole_repo_only_command_is_skipped_with_reason(lh, tmp_path):
    root = tmp_path / "web"
    (root / "src").mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"scripts": {"lint": "turbo run lint"}}),
                                       encoding="utf-8")
    _profile(root, [{"language": "node", "commands": {"lint": "npm run lint"}}])
    f = root / "src" / "a.ts"
    f.write_text("x\n", encoding="utf-8")
    code, _, out = lh.run_hook(_event(f), root)
    assert code == 0 and "весь репозиторий" in _context(out)


# ── side-effect: где линтер НЕ зовётся ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("rel", [".ai/managed/x.py", "node_modules/pkg/a.py", ".venv/lib/a.py",
                                 "build/gen.py", "docs/readme.md"])
def test_service_paths_and_non_code_are_skipped(lh, py_child, rel):
    root, log = py_child
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("BAD\n", encoding="utf-8")
    assert lh.run_hook(_event(f), root) == (0, "", "")
    assert _calls(log) == [], f"линтер позван на {rel}"


def test_file_outside_the_child_is_skipped(lh, py_child, tmp_path):
    root, log = py_child
    f = tmp_path / "elsewhere.py"
    f.write_text("BAD\n", encoding="utf-8")
    assert lh.run_hook(_event(f), root) == (0, "", "")
    assert _calls(log) == []


@pytest.mark.parametrize("value", ["off", "false", "disabled"])
def test_opt_out_in_config_disables_the_hook(lh, py_child, value):
    root, log = py_child
    (root / ".ai-ops.yaml").write_text(f"standard:\n  lint_hook: {value}\n", encoding="utf-8")
    f = root / "src" / "a.py"
    f.write_text("BAD\n", encoding="utf-8")
    assert lh.run_hook(_event(f), root) == (0, "", "")
    assert _calls(log) == []


def test_config_without_the_key_keeps_the_hook_on(lh, py_child):
    root, _ = py_child
    (root / ".ai-ops.yaml").write_text("standard:\n  version: 7\n", encoding="utf-8")
    f = root / "src" / "a.py"
    f.write_text("BAD\n", encoding="utf-8")
    assert lh.run_hook(_event(f), root)[0] == 2


# ── вход `ci`: весь репозиторий, честно о пропуске ──────────────────────────────────────────────

def _ci_child(tmp_path, commands: dict, fake: str = "ruff"):
    root = tmp_path / "child"
    (root / "src").mkdir(parents=True)
    bindir = tmp_path / "bin"
    _fake_linter(bindir / fake, tmp_path / "ci.log")
    prof = tmp_path / "profile.json"
    prof.write_text(json.dumps({"stacks": [{"language": "python", "commands": commands}]}),
                    encoding="utf-8")
    return root, bindir, prof


def test_ci_passes_when_the_lint_command_passes(lh, tmp_path, monkeypatch):
    root, bindir, prof = _ci_child(tmp_path, {"lint": "ruff check src/ok.py"})
    (root / "src" / "ok.py").write_text("x\n", encoding="utf-8")
    monkeypatch.setenv("PATH", os.pathsep.join([str(bindir), "/usr/bin", "/bin"]))
    code, lines = lh.run_ci(root, prof)
    assert code == 0 and any("пройдено" in ln for ln in lines), lines


def test_ci_fails_on_violations(lh, tmp_path, monkeypatch):
    root, bindir, prof = _ci_child(tmp_path, {"lint": "ruff check src/bad.py"})
    (root / "src" / "bad.py").write_text("BAD\n", encoding="utf-8")
    monkeypatch.setenv("PATH", os.pathsep.join([str(bindir), "/usr/bin", "/bin"]))
    code, lines = lh.run_ci(root, prof)
    assert code == 1
    assert any(ln.startswith("::error::") and "НЕ пройдено" in ln for ln in lines), lines
    assert any("E001" in ln for ln in lines), "причина провала не показана"


def test_ci_without_linter_warns_plainly_not_silently(lh, tmp_path):
    root, _, prof = _ci_child(tmp_path, {"lint": None, "test": "pytest"})
    code, lines = lh.run_ci(root, prof)
    assert code == 0
    text = "\n".join(lines)
    assert "::warning::" in text and "НЕ исполнялся" in text and "не найден" in text, text


def test_ci_declared_but_missing_tool_is_red(lh, tmp_path, monkeypatch):
    root, _, prof = _ci_child(tmp_path, {"lint": "no-such-linter-xyz ."})
    code, lines = lh.run_ci(root, prof)
    assert code == 1 and any("не нашлась" in ln for ln in lines), lines


def test_ci_refuses_format_command_that_rewrites(lh, tmp_path, monkeypatch):
    root, bindir, prof = _ci_child(tmp_path, {"lint": "ruff check src", "format": "prettier --write ."})
    monkeypatch.setenv("PATH", os.pathsep.join([str(bindir), "/usr/bin", "/bin"]))
    code, lines = lh.run_ci(root, prof)
    assert any("переписывает файлы" in ln and "НЕ проверен" in ln for ln in lines), lines
    assert code == 0


# ── имя файла, похожее на флаг: линтер обязан получить ПУТЬ, а не опцию ──────────────────────────

@pytest.mark.parametrize("lang,lint,tool,bin_rel,name,expected", [
    ("python", "ruff check .", "ruff", ".venv/bin/ruff", "-rf.py",
     ["check", "--force-exclude", "./-rf.py"]),
    ("python", "flake8", "flake8", ".venv/bin/flake8", "--fix.py", ["./--fix.py"]),
    ("node", "eslint .", "eslint", "node_modules/.bin/eslint", "--fix.js", ["./--fix.js"]),
    ("node", "biome lint .", "biome", "node_modules/.bin/biome", "-rf.ts", ["lint", "./-rf.ts"]),
], ids=["ruff", "flake8", "eslint", "biome"])
def test_dash_named_file_reaches_the_linter_as_a_path(lh, tmp_path, lang, lint, tool, bin_rel,
                                                     name, expected):
    """Файл `--fix.js`/`-rf.py` в корне агент создать может; без `./` линтер прочёл бы его как флаг.

    Проверено на живом ruff: `ruff check -rf.py` — отказ разбора аргументов (код 2), а
    `ruff check ./-rf.py` — обычная проверка файла."""
    root = tmp_path / "child"
    root.mkdir()
    _profile(root, [{"language": lang, "commands": {"lint": lint}}])
    log = tmp_path / f"{tool}.log"
    _fake_linter(root / bin_rel, log)
    f = root / name
    f.write_text("BAD\n", encoding="utf-8")
    code, err, _ = lh.run_hook(_event(f), root)
    (call,) = _calls(log)
    assert call.split() == expected, call
    assert code == 2 and tool in err, "файл-«флаг» не дошёл до линтера как файл"


def test_plain_paths_are_not_rewritten(lh):
    assert lh._as_path_arg("src/-a.py") == "src/-a.py"
    assert lh._as_path_arg("a.py") == "a.py"
    assert lh._as_path_arg("-x.py") == "./-x.py"


def test_ci_writes_step_summary(lh, tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    lh._summary(["python: lint `ruff check .` — пройдено", "    деталь не в сводку"])
    text = summary.read_text(encoding="utf-8")
    assert "Линт дочки" in text and "пройдено" in text and "деталь" not in text


def _codex_event(root, patch):
    return {"tool_name": "apply_patch", "cwd": str(root), "tool_input": {"command": patch}}


def test_codex_patch_checks_the_changed_file(lh, py_child):
    root, log = py_child
    file = root / "src/changed.py"
    file.write_text("BAD\n", encoding="utf-8")
    event = _codex_event(root, "*** Begin Patch\n*** Add File: src/changed.py\n+BAD\n*** End Patch")
    rc, err, _ = lh.run_hook(event, root)
    assert rc == 2 and "E001" in err
    assert len(_calls(log)) == 1 and "src/changed.py" in _calls(log)[0]


def test_codex_patch_checks_every_existing_destination(lh, py_child):
    root, log = py_child
    (root / "src/clean.py").write_text("OK\n", encoding="utf-8")
    (root / "src/moved.py").write_text("BAD\n", encoding="utf-8")
    event = _codex_event(root, "*** Begin Patch\n*** Update File: src/clean.py\n@@\n+OK\n"
                        "*** Update File: src/old.py\n*** Move to: src/moved.py\n@@\n+BAD\n*** End Patch")
    assert lh.run_hook(event, root)[0] == 2
    assert len(_calls(log)) == 1
    assert "src/clean.py" in _calls(log)[0]
    assert any("src/moved.py" in call for call in _calls(log))


def test_codex_malformed_payload_is_explicitly_not_checked(lh, py_child):
    root, log = py_child
    rc, _, out = lh.run_hook(_codex_event(root, "not a patch"), root)
    assert rc == 0 and "НЕ проверена" in out
    assert not _calls(log)


def test_codex_deleted_file_does_not_lint_another_file(lh, py_child):
    root, log = py_child
    event = _codex_event(root, "*** Begin Patch\n*** Delete File: src/deleted.py\n*** End Patch")
    assert lh.run_hook(event, root) == (0, "", "")
    assert not _calls(log)


def test_codex_batch_deadline_reports_unchecked_tail(lh, py_child, monkeypatch):
    root, log = py_child
    for name in ("a", "b"):
        (root / f"src/{name}.py").write_text("OK\n", encoding="utf-8")
    clock, execute, command = [0], lh._execute_lint, lh.per_file_command

    def separate_commands(*args):
        argv, cwd, why = command(*args)
        argv.insert(-1, "--group=" + args[1])
        return argv, cwd, why

    def run_then_exhaust(*args):
        result = execute(*args)
        clock[0] = 10000
        return result

    monkeypatch.setattr(lh.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(lh, "per_file_command", separate_commands)
    monkeypatch.setattr(lh, "_execute_lint", run_then_exhaust)
    event = _codex_event(root, "*** Begin Patch\n*** Add File: src/a.py\n+OK\n"
                        "*** Add File: src/b.py\n+OK\n*** End Patch")
    code, _, out = lh.run_hook(event, root)
    assert code == 0 and "НЕ проверена" in out and "src/b.py" in out
    assert len(_calls(log)) == 1 and "src/a.py" in _calls(log)[0]


def test_patch_batches_compatible_files_without_hiding_bad_first_target(lh, py_child):
    root, log = py_child
    (root / "src/bad.py").write_text("BAD\n", encoding="utf-8")
    (root / "src/clean.py").write_text("OK\n", encoding="utf-8")
    patch = "*** Begin Patch\n*** Add File: src/bad.py\n+BAD\n*** Add File: src/clean.py\n+OK\n*** End Patch"
    code, err, _ = lh.run_hook(_codex_event(root, patch), root)
    assert code == 2 and "src/bad.py" in err
    assert len(_calls(log)) == 1, "один совместимый линтер не должен стартовать на каждый файл"
    assert "src/bad.py" in _calls(log)[0] and "src/clean.py" in _calls(log)[0]


def test_patch_keeps_monorepo_linters_and_working_directories_separate(lh, tmp_path):
    root, log = tmp_path / "child", tmp_path / "calls.log"
    root.mkdir()
    (root / "package.json").write_text(json.dumps({"scripts": {"lint": "eslint ."}}), encoding="utf-8")
    _profile(root, [{"language": "node", "commands": {"lint": "npm run lint"}}])
    for name, content in [("a", "BAD"), ("b", "OK")]:
        package = root / "packages" / name
        (package / "src").mkdir(parents=True)
        (package / "src/file.ts").write_text(content, encoding="utf-8")
        _fake_linter(package / "node_modules/.bin/eslint", log)
    patch = "*** Begin Patch\n*** Update File: packages/a/src/file.ts\n@@\n+BAD\n*** Update File: packages/b/src/file.ts\n@@\n+OK\n*** End Patch"
    code, err, _ = lh.run_hook(_codex_event(root, patch), root)
    assert code == 2 and "packages/a/src/file.ts" in err
    assert _calls(log) == ["src/file.ts", "src/file.ts"], "оба отдельных package cwd должны проверяться"


def test_patch_preserves_dash_and_space_targets(lh, py_child):
    root, log = py_child
    (root / "--fix.py").write_text("BAD\n", encoding="utf-8")
    (root / "src/space name.py").write_text("OK\n", encoding="utf-8")
    patch = "*** Begin Patch\n*** Add File: --fix.py\n+BAD\n*** Add File: src/space name.py\n+OK\n*** End Patch"
    code, err, _ = lh.run_hook(_codex_event(root, patch), root)
    assert code == 2 and "--fix.py" in err
    assert len(_calls(log)) == 1 and "./--fix.py" in _calls(log)[0]


def test_failed_batch_does_not_hide_an_individual_violation(lh, py_child):
    root, log = py_child
    (root / "src/bad.py").write_text("BAD\n", encoding="utf-8")
    (root / "src/crash.py").write_text("CRASH\n", encoding="utf-8")
    patch = "*** Begin Patch\n*** Add File: src/bad.py\n+BAD\n*** Add File: src/crash.py\n+CRASH\n*** End Patch"
    code, err, _ = lh.run_hook(_codex_event(root, patch), root)
    assert code == 2 and "src/bad.py" in err and "не отработал (код 2" in err
    assert len(_calls(log)) == 3, "после отказа batch нужны отдельные результаты в оставшемся бюджете"


def test_patch_deduplicates_go_package_targets(lh, py_child):
    root, log = py_child
    _fake_linter(root / ".venv/bin/golangci-lint", log)
    _profile(root, [{"language": "go", "commands": {"lint": "golangci-lint run"}}])
    paths = ["internal/a/one.go", "internal/a/two.go", "internal/b/main.go"]
    for path in paths:
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("package sample\n", encoding="utf-8")
    patch = "*** Begin Patch\n" + "".join(f"*** Add File: {p}\n+package sample\n" for p in paths) + "*** End Patch"
    assert lh.run_hook(_codex_event(root, patch), root) == (0, "", "")
    assert _calls(log) == ["run ./internal/a ./internal/b"]

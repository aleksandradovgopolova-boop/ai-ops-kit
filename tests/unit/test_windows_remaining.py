"""Windows: остаточные сбои после #1619 (аудит 02.12.2026).

Каждый тест работает и на POSIX, и на настоящем Windows runner (джоба windows-team-hook):
там же проверяется, что клон кита выдаётся в LF и что POSIX-only пути не падают AttributeError.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]
RUSSIAN = "ИИ-Среда: проверить «И» (UTF-8 байт 0x98)"


def _installer():
    sys.path.insert(0, str(KIT / "installer"))
    spec = importlib.util.spec_from_file_location("installer_windows_remaining", KIT / "installer" / "ai_ops.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── 1. Проба подготовленного обновления читает задачу в UTF-8 независимо от системной кодировки ──

def test_prepared_probe_reads_task_as_utf8_and_forces_utf8_mode(tmp_path):
    from ai_ops_kit.lifecycle import session_prepared_update as prepared
    assert "read_text(encoding='utf-8')" in prepared.PROBE
    assert "read_text())" not in prepared.PROBE, "неявная кодировка вернулась в PROBE"
    env = prepared._environment(tmp_path)
    assert env["PYTHONUTF8"] == "1", "PYTHON* вычищаются; UTF-8 mode пробы задаётся явно"
    with pytest.raises(UnicodeDecodeError):
        RUSSIAN.encode("utf-8").decode("cp1251")  # исходная сигнатура полевого отчёта


# ── 2. finalize RESEARCH: размеры файлов задачи без O_DIRECTORY/dir_fd ──

def _research_tree(root):
    directory = root / "features" / "session-r1"
    directory.mkdir(parents=True)
    # Байты, а не write_text: на Windows текстовый режим сам добавил бы CR.
    (directory / "proposal.md").write_bytes(RUSSIAN.encode("utf-8"))
    (directory / "spec.yaml").write_bytes(b"kind: spec\n")
    allowed = {f"features/session-r1/{n}" for n in ("proposal.md", "spec.yaml", "verification.md")}
    return directory, allowed


def test_research_sizes_windows_path_matches_and_skips_missing(tmp_path):
    from ai_ops_kit.cli import project_session_completion as completion
    from ai_ops_kit.cli import project_session_resume as resume
    directory, allowed = _research_tree(tmp_path)
    sizes = resume.research_file_sizes_windows(tmp_path, "features/session-r1/proposal.md", allowed)
    assert sizes == {"features/session-r1/proposal.md": len(RUSSIAN.encode("utf-8")),
                     "features/session-r1/spec.yaml": len(b"kind: spec\n")}
    # На этой ОС штатная функция даёт тот же снимок (на Windows она и есть Windows-путь).
    assert completion._research_file_sizes(tmp_path, "features/session-r1/proposal.md", allowed) == sizes


def test_research_sizes_windows_refuses_linked_directory_and_file(tmp_path):
    from ai_ops_kit.cli import project_session_resume as resume
    real, allowed = _research_tree(tmp_path / "real")
    (tmp_path / "features").mkdir()
    try:
        os.symlink(real, tmp_path / "features" / "session-r1", target_is_directory=True)
        os.symlink(real / "spec.yaml", real / "verification.md")
    except (OSError, NotImplementedError):
        pytest.skip("symlink недоступен (Windows без режима разработчика)")
    with pytest.raises(ValueError, match="не является обычным каталогом"):
        resume.research_file_sizes_windows(tmp_path, "features/session-r1/proposal.md", allowed)
    sizes = resume.research_file_sizes_windows(tmp_path / "real", "features/session-r1/proposal.md", allowed)
    assert "features/session-r1/verification.md" not in sizes, "ссылка не считается файлом задачи"


# ── 3. Перенос состояния открытых сессий: понятный отказ в Windows вместо трассировки ──

def test_session_migration_refuses_clearly_on_windows(tmp_path, monkeypatch, capsys):
    from ai_ops_kit.cli import project_session_migrate as migrate
    if os.name != "nt":
        monkeypatch.setattr(migrate, "os", types.SimpleNamespace(name="nt"))
    before = sorted(tmp_path.iterdir())
    code = migrate.main(["capture", "--project", str(tmp_path), "--snapshot", str(tmp_path / "s.json"),
                         "--quiescent-window"])
    assert code == 2
    err = capsys.readouterr().err
    assert "в Windows не поддерживается" in err and "./ai-ops update" in err
    assert sorted(tmp_path.iterdir()) == before, "отказ до любой записи"


# ── 4. Окончания строк: клон кита и служебные файлы дочки в LF ──

def test_kit_checkout_is_lf_on_every_os():
    rules = (KIT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "* text=auto eol=lf" in rules
    for name in ("installer/ai_ops.py", "ai-ops", "templates/runtime/team_hook.py"):
        path = KIT / name
        if path.is_file():
            assert b"\r\n" not in path.read_bytes(), f"{name}: CRLF в рабочем дереве кита"


def test_child_gitattributes_lf_rules_on_fresh_install_only(tmp_path):
    ai_ops = _installer()
    rules = ("/ai-ops text eol=lf", ".ai/** text=auto eol=lf", ".claude/** text=auto eol=lf")
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    assert ai_ops.ensure_gitattributes(fresh) == "created"
    data = (fresh / ".gitattributes").read_bytes()
    assert b"\r\n" not in data and all(rule in data.decode("utf-8").splitlines() for rule in rules)

    # Установленная дочка: файл продукта не меняется (иначе устаревают открытые задачи сессий).
    old = tmp_path / "old"
    old.mkdir()
    legacy = ("*.png binary\n\n" + ai_ops._GITATTRIBUTES_MARK + "\n.ai/project/report-history/*.jsonl merge=union\n").encode("utf-8")
    (old / ".gitattributes").write_bytes(legacy)
    assert ai_ops.ensure_gitattributes(old) == "present"
    assert (old / ".gitattributes").read_bytes() == legacy


def test_installer_text_writes_control_newline():
    """Текстовая запись установщика без newline= на Windows дала бы CRLF (#1305)."""
    offenders = []
    for path in sorted((KIT / "installer").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or any(k.arg == "newline" for k in node.keywords):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "write_text":
                offenders.append(f"{path.name}:{node.lineno}")
            elif isinstance(func, ast.Name) and func.id == "open":
                mode = next((k.value.value for k in node.keywords if k.arg == "mode"),
                            node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else "r")
                if isinstance(mode, str) and set(mode) & set("wax") and "b" not in mode:
                    offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, offenders


# ── 5. Провенанс не уносит локальный путь клона (имя пользователя Windows) в репозиторий ──

def test_provenance_omits_local_clone_path(tmp_path):
    ai_ops = _installer()
    ai_ops.write_provenance("9.9.9", root=tmp_path)
    data = (tmp_path / ".provenance.json").read_bytes()
    doc = json.loads(data)
    assert "path" not in doc["source_identity"]
    assert str(KIT) not in data.decode("utf-8")
    assert doc["source"] and doc["source"] != str(KIT)
    assert b"\r\n" not in data


def test_installer_subprocess_text_names_its_encoding():
    """`text=True` без encoding= читает вывод кодировкой локали (#1642, найдено сквозным тестом).

    На Windows с PYTHONUTF8=0 git печатает путь с кириллицей в UTF-8, чтение в cp1252 падает в
    потоке чтения, stdout приходит None — и `init` обрывался AttributeError на имени проекта.
    """
    offenders = []
    for path in sorted((KIT / "installer").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            kw = {k.arg: k.value for k in node.keywords}
            if isinstance(kw.get("text"), ast.Constant) and kw["text"].value is True and "encoding" not in kw:
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, offenders


HOOK_PATH = ("ai_ops_kit/shared", "ai_ops_kit/cli/project_session*.py", "ai_ops_kit/lifecycle/project_session*.py",
             "ai_ops_kit/lifecycle/session*.py", "templates/runtime/team_hook.py")


def _locale_text_io(path):
    """Текстовый ввод-вывод, который на Windows молча берёт кодировку локали. -> [строка]."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        kw = {k.arg: k.value for k in node.keywords}
        name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
        named = "encoding" in kw or "errors" in kw
        if isinstance(kw.get("text"), ast.Constant) and kw["text"].value is True and not named:
            found.append(node.lineno)
        elif name == "read_text" and not node.args and not named:
            found.append(node.lineno)
    return found


def test_hook_path_text_io_names_its_encoding():
    """Хуки сессии на русской Windows (cp1251, PYTHONUTF8=0) читают UTF-8 и вывод git (#1619, сценарий 1).

    Полевой отчёт: «ошибка декодирования байта 0x98» внутри файлов спецификации и плана. Чтения в
    cli/project_session* уже идут байтами (#1621); здесь — общий путь: git и квитанции происхождения.
    """
    offenders = []
    for pattern in HOOK_PATH:
        paths = sorted(KIT.glob(pattern)) if "*" in pattern or pattern.endswith(".py") else sorted((KIT / pattern).glob("*.py"))
        for path in paths:
            offenders += [f"{path.relative_to(KIT).as_posix()}:{line}" for line in _locale_text_io(path)]
    assert not offenders, offenders


def test_git_output_with_cyrillic_is_read_as_utf8(tmp_path, monkeypatch):
    """Ветка с кириллицей: вывод git — UTF-8; чтение локалью давало мусор или UnicodeDecodeError."""
    from ai_ops_kit.shared import gitio
    subprocess.run(["git", "init", "-q", "-b", "ии-среда", str(tmp_path)], check=True)
    rc, out, _err = gitio.run(["symbolic-ref", "--short", "HEAD"], cwd=tmp_path)
    assert rc == 0 and out == "ии-среда", out

#!/usr/bin/env python3
"""Тесты инсталлятора `installer/ai_ops.py` — точка входа `./ai-ops`, байткод, selftest.

Разрез монолита tests/unit/test_installer.py; общая инфраструктура — в `_installer_helpers.py`.
"""

import importlib.util
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from _installer_helpers import _path_python_with_pyyaml

KIT = Path(__file__).resolve().parents[2]
INSTALLER = KIT / "installer" / "ai_ops.py"

pytestmark = pytest.mark.unit


def _git_root():
    """Корень установленного Git (там bin\\sh.exe и usr\\bin) | None.

    От найденного git.exe вверх: cmd\\git.exe -> 1, mingw64\\bin\\git.EXE / usr\\bin\\git.exe -> 2
    (какой нашёлся — зависит от того, чем запущен pytest)."""
    git = shutil.which("git")
    if not git:
        return None
    exe = Path(git).resolve()
    for up in (1, 2):
        if len(exe.parents) > up and (exe.parents[up] / "bin" / "sh.exe").is_file():
            return exe.parents[up]
    return None


def _wrapper_argv(entry: Path) -> list:
    """Как запустить POSIX-обёртку `./ai-ops`: на Windows — через sh из Git (#1641).

    Прямой запуск sh-скрипта CreateProcess не умеет (WinError 193); владелец на Windows зовёт
    обёртку из Git Bash, и тест повторяет ровно этот путь. System32\\bash.exe может указывать
    на WSL (см. test_team_hook_windows), поэтому sh берётся от установленного Git."""
    if os.name != "nt":
        return [str(entry)]
    root = _git_root()
    if root is not None:
        return [str(root / "bin" / "sh.exe"), str(entry)]
    if shutil.which("sh"):
        return [shutil.which("sh"), str(entry)]
    pytest.skip("на Windows нет sh (Git Bash) — POSIX-обёртку ./ai-ops запустить нечем")


def _minimal_env(installed: Path, **extra) -> dict:
    """Окружение «PATH без python»: на Windows процессам нужны системные переменные, кодировка
    дочернего python обязана совпадать с кодировкой чтения в тесте (PYTHONUTF8 наследуется),
    а sh нужны coreutils (dirname, pwd) — usr\\bin Git, где python нет."""
    env = {"PATH": str(installed / "no-python-here"),
           "HOME": os.environ.get("HOME") or str(installed), **extra}
    if os.name == "nt":
        for var in ("SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "PATHEXT", "PYTHONUTF8"):
            if os.environ.get(var):
                env[var] = os.environ[var]
        root = _git_root()
        if root is not None:
            env["PATH"] += os.pathsep + str(root / "usr" / "bin")
    return env


def _load_installer():
    """Импортировать installer/ai_ops.py как модуль (он не пакет — грузим по пути)."""
    spec = importlib.util.spec_from_file_location("installer_ai_ops_under_test", INSTALLER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ai_ops():
    return _load_installer()



def test_installer_namespace_views_preserve_write_permissions(ai_ops, monkeypatch):
    core = ai_ops._core()
    namespace = {"REPO_ROOT": KIT}
    readonly = core._installer_view(namespace)
    writable = core._installer_view(namespace, writable=True)
    assert readonly.REPO_ROOT == KIT
    with pytest.raises(AttributeError):
        readonly.REPO_ROOT = KIT / "other"
    with pytest.raises(AttributeError):
        _ = writable.absent
    writable.REPO_ROOT = KIT / "updated"
    assert namespace["REPO_ROOT"] == KIT / "updated"
    assert readonly.REPO_ROOT == KIT / "updated"
    monkeypatch.setitem(sys.modules, "ai_ops", ai_ops)
    assert core._installer_view(None) is ai_ops


def test_installer_subhub_does_not_freeze_an_old_namespace(ai_ops, monkeypatch):
    core = ai_ops._core()
    delivery = core._load("delivery_ops")
    first = {"REPO_ROOT": KIT / "first"}
    second = {"REPO_ROOT": KIT / "second"}
    monkeypatch.setattr(core, "_AO_NS", first)
    assert delivery._ao().REPO_ROOT == first["REPO_ROOT"]
    monkeypatch.setattr(core, "_AO_NS", second)
    assert delivery._ao().REPO_ROOT == second["REPO_ROOT"]
    delivery._ao().REPO_ROOT = KIT / "changed"
    assert second["REPO_ROOT"] == KIT / "changed"
    assert first["REPO_ROOT"] == KIT / "first"


def test_installer_satellite_keeps_its_own_namespace(ai_ops, monkeypatch):
    core = ai_ops._core()
    setup = ai_ops._setup_ops()
    local = {"REPO_ROOT": KIT / "setup"}
    monkeypatch.setattr(setup, "_AO_NS", local)
    monkeypatch.setattr(core, "_AO_NS", {"REPO_ROOT": KIT / "core"})
    assert setup._ao().REPO_ROOT == local["REPO_ROOT"]
    setup._ao().REPO_ROOT = KIT / "new"
    assert local["REPO_ROOT"] == KIT / "new"
    assert core._AO_NS["REPO_ROOT"] == KIT / "core"


def test_child_gets_a_runnable_entry_point(installed):
    """НАХОДКА РЕВЬЮ, ломавшая обещание слоя коммуникации на ПЕРВОЙ команде: все подсказки кита
    печатали `ai-ops …`, а такой команды не существует — ни `console_scripts`, ни файла. Владелец
    копировал строку и получал `command not found`.

    Политика требует в каждом сообщении «что дальше». Пункт, который нельзя выполнить, этому
    требованию не удовлетворяет: в подсказке обязано быть то, что копируется и запускается.
    """
    import os
    import subprocess
    if not _path_python_with_pyyaml():
        pytest.skip("в PATH нет python3 с pyyaml — на этой машине кит не запускается, "
                    "и тест обёртки мерил бы окружение, а не её")
    entry = installed / "ai-ops"
    assert entry.is_file(), "в репозиторий не положена запускаемая точка входа"
    assert os.access(entry, os.X_OK), "точка входа не исполняемая"
    # Кодировка фиксируется с обеих сторон: без этого на Windows дочерний python пишет той
    # кодировкой, какую продиктует его окружение (локаль/PYTHONIOENCODING/PYTHONUTF8), а тест
    # читает своей — и русский ответ то бился, то ронял поток чтения (#1641).
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([*_wrapper_argv(entry), "status"], cwd=str(installed), env=env,
                       capture_output=True, timeout=120, encoding="utf-8", errors="replace")
    assert r.returncode in (0, 1), f"./ai-ops status не работает: {r.returncode} {r.stderr[:300]}"
    # `status` — ПРОДУКТОВЫЙ вопрос («что идёт прямо сейчас»), а не отчёт о слое кита: у владельца
    # это первое значение слова. Состояние самого кита спрашивают реже и зовут `kit-status`.
    assert "идёт" in r.stdout or "не начата" in r.stdout, r.stdout[:300]
    assert "managed" not in r.stdout, "продуктовый вопрос ответил отчётом о внутренностях кита"


def test_entry_point_without_usable_python_says_what_to_do(installed):
    """fail-closed: нет интерпретатора с pyyaml -> внятное сообщение, а НЕ трейсбек.

    До ревизии 2026-08-11 обёртка звала голое `python3` из PATH. На машине, где pyyaml стоит в
    другом интерпретаторе (brew поднял минорную версию; кит ставили из venv), владелец получал
    `ModuleNotFoundError: No module named 'yaml'` — трейсбек вместо сообщения, на ПЕРВОЙ команде.
    Пустой PATH здесь моделирует именно это: ни один кандидат не пригоден.
    """
    import subprocess
    entry = installed / "ai-ops"
    env = _minimal_env(installed)
    r = subprocess.run([*_wrapper_argv(entry), "status"], cwd=str(installed), env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 2, f"ожидался fail-closed rc=2, получено {r.returncode}"
    err = r.stderr
    assert "Traceback" not in err and "ModuleNotFoundError" not in err, (
        f"вместо сообщения показан трейсбек:\n{err[:400]}")
    assert "pyyaml" in err, f"не названа причина:\n{err[:400]}"
    assert "AI_OPS_PYTHON" in err and "pip install" in err, (
        f"сказано, что сломано, но не сказано, что делать:\n{err[:400]}")


def test_entry_point_honours_explicit_interpreter(installed):
    """positive + side-effect proof: AI_OPS_PYTHON сильнее перебора PATH.

    Явное слово владельца обязано работать даже когда в PATH пригодного python3 нет вообще —
    иначе на машине с нестандартным окружением кит остаётся незапускаемым при живом интерпретаторе.
    """
    import subprocess
    entry = installed / "ai-ops"
    # PYTHONDONTWRITEBYTECODE в env НЕ передаём намеренно — так запускает владелец, и именно так
    # был найден дефект: успешная команда роняла 11 `.pyc` в checksummed managed-слой.
    env = _minimal_env(installed, AI_OPS_PYTHON=sys.executable)

    # side-effect proof: кит не сорит в чужом репозитории. `.gitignore` установщик в дочку не
    # пишет, поэтому байткод в managed уехал бы в коммит владельца по `git add -A`.
    # R-39: замеряем ТОЛЬКО эффект своей команды — снимок до/до сравнивается со снимком после.
    # Фикстура `installed` общая на модуль, и раньше этот assert краснел из-за байткода СОСЕДА,
    # показывая при этом на обёртку, которая байткод как раз подавляет.
    def _pyc():
        return {str(p.relative_to(installed)) for p in (installed / ".ai" / "managed").rglob("*.pyc")}

    before = _pyc()
    r = subprocess.run([*_wrapper_argv(entry), "status"], cwd=str(installed), env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode in (0, 1), (
        f"AI_OPS_PYTHON={sys.executable} не был использован: rc={r.returncode}\n{r.stderr[:400]}")
    assert "идёт" in r.stdout or "не начата" in r.stdout, r.stdout[:300]
    left = sorted(_pyc() - before)
    assert not left, f"команда оставила байткод кита в managed-слое дочки: {left[:5]}"


def test_direct_installer_call_leaves_no_bytecode(installed):
    """R-39: у кита ДВА документированных входа, а защита стояла на одном.

    Обёртка `./ai-ops` экспортирует `PYTHONDONTWRITEBYTECODE=1` с ревизии 11.08, но прямой вызов
    `python3 ~/ai-ops-kit/installer/ai_ops.py doctor` описан наравне с ней — и оставлял байткод.
    Замер до правки: 19 файлов `.pyc` в checksummed `.ai/managed` за одну команду. Так и должно
    быть по устройству: `doctor` намеренно импортирует доставленную копию из managed, а не свою.
    """
    import subprocess

    def _pyc():
        return {str(p.relative_to(installed)) for p in (installed / ".ai" / "managed").rglob("*.pyc")}

    before = _pyc()
    r = subprocess.run([sys.executable, str(INSTALLER), "doctor"], cwd=str(installed),
                       capture_output=True, text=True, timeout=180)
    assert "Traceback" not in (r.stdout + r.stderr), (r.stdout + r.stderr)[-400:]
    left = sorted(_pyc() - before)
    assert not left, (
        f"прямой вызов установщика оставил байткод в checksummed managed-слое: {left[:5]} "
        f"(всего {len(left)}); `.gitignore` в дочку не пишется — это уедет в коммит владельца")


@pytest.mark.parametrize("script", [
    # v4.0: плоский слой tools/ снят. Напрямую из managed запускают валидаторы
    # (ai_ops_kit/validation/*.py через _bootstrap); модули пакета зовутся `-m ai_ops_kit...`.
    pytest.param("ai_ops_kit/validation/validate_ai_ops_child.py", id="валидатор"),
])
def test_running_from_managed_leaves_no_bytecode(installed, script):
    """R-39, третий и четвёртый входы: человек зовёт код ИЗ managed напрямую.

    Так это описано в документации и так родился F-025. Обёртка `./ai-ops` тут не участвует,
    поэтому защита живёт в самих `_bootstrap` — условно, только когда корень оказался
    managed-слоем дочки. В дереве самого кита байткод остаётся нормой.

    Переменную `PYTHONDONTWRITEBYTECODE` из окружения СНИМАЕМ намеренно: её ставят группы CI, и
    без снятия тест был бы зелёным в CI по чужой причине, ничего не проверяя.
    """
    import subprocess

    def _pyc():
        return {str(p.relative_to(installed)) for p in (installed / ".ai" / "managed").rglob("*.pyc")}

    env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
    before = _pyc()
    r = subprocess.run([sys.executable, str(installed / ".ai" / "managed" / script)],
                       cwd=str(installed), capture_output=True, text=True, timeout=300, env=env)
    left = sorted(_pyc() - before)
    assert not left, (
        f"запуск `{script}` из managed оставил байткод в checksummed-слое: {left[:5]} "
        f"(всего {len(left)}); слой сверяется контрольными суммами — кит примет это за правку "
        f"владельца (F-025). rc={r.returncode}")


def test_hints_point_to_something_runnable(installed, ai_ops):
    """Ни одна подсказка не должна учить неработающей команде."""
    import subprocess
    out = subprocess.run(["python3", str(ai_ops.PKG / "installer" / "ai_ops.py"), "doctor"],
                         cwd=str(installed), capture_output=True, text=True, timeout=180).stdout
    bad = [ln for ln in out.splitlines()
           if "`ai-ops " in ln and "./ai-ops" not in ln and "python3" not in ln]
    assert not bad, f"подсказки учат несуществующей команде: {bad[:3]}"


@pytest.mark.slow   # тяжёлая обёртка селфтеста: в быстрый профиль не входит
def test_installer_selftest_passes():
    """Собственный selftest инсталлятора остаётся зелёным (не подменяем его этими тестами)."""
    r = subprocess.run([sys.executable, str(INSTALLER), "--selftest"],
                       cwd=str(KIT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]


def _external_audit_env(tmp_path):
    from tests import ambient
    env = {k: v for k, v in ambient.env(tmp_path).items() if not k.startswith('GIT_')}
    config = tmp_path / 'empty-git-config'
    config.write_bytes(b'')
    env.update(GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM='1', GIT_OPTIONAL_LOCKS='0',
               GIT_CEILING_DIRECTORIES=str(tmp_path.resolve()))
    return env


def _external_architecture(root, env):
    from tests import ambient
    return subprocess.run(ambient.command([str(INSTALLER), 'audit', 'architecture', '--json']),
                          cwd=root, env=env, capture_output=True, text=True, encoding='utf-8', timeout=30)


def _audit_inventory(root):
    result = {}
    for path in root.rglob('*'):
        mode = stat.S_IMODE(path.lstat().st_mode)
        if path.is_symlink():
            result[path.relative_to(root).as_posix()] = ('link', mode, os.readlink(path))
        elif path.is_file():
            result[path.relative_to(root).as_posix()] = ('file', mode, hashlib.sha256(path.read_bytes()).hexdigest())
        else:
            result[path.relative_to(root).as_posix()] = ('directory', mode)
    return result


@pytest.fixture
def external_audit_project(tmp_path):
    env = _external_audit_env(tmp_path)
    root = tmp_path / 'проект с пробелом'
    root.mkdir()
    template = tmp_path / 'empty-git-template'
    template.mkdir()
    for args in (['init', '-q', '--template', str(template)], ['config', 'user.name', 'Fixture'],
                 ['config', 'user.email', 'fixture@example.invalid']):
        subprocess.run(['git', *args], cwd=root, env=env, check=True, capture_output=True)
    (root / 'src').mkdir()
    (root / 'src/app.py').write_text('raise RuntimeError("project code must not execute")\n', encoding='utf-8')
    (root / 'package.json').write_text('{"dependencies":{"zod":"1.0"}}\n', encoding='utf-8')
    # Keep background Git maintenance out of the subsequent filesystem snapshot.
    for args in (['add', '.'], ['commit', '-qm', 'chore: seed audit fixture']):
        subprocess.run(['git', '-c', 'maintenance.auto=false', '-c', 'gc.auto=0', *args],
                       cwd=root, env=env, check=True, capture_output=True)
    return root, env


@pytest.mark.critical_path
def test_external_audit_reports_existing_project_without_install(external_audit_project):
    root, env = external_audit_project
    result = _external_architecture(root, env)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, env=env).decode().strip()
    assert report['kind'] == 'ArchitectureBaseline' and report['sha'] == head
    assert report['module_map']['top_level_code_dirs']['src'] == 1
    assert report['dependencies']['node']['dependencies'] == 1
    assert not (root / '.ai').exists() and not (root / '.ai-ops.yaml').exists()


@pytest.mark.critical_path
def test_external_audit_without_git_does_not_invent_a_revision(tmp_path):
    root = tmp_path / 'без git'
    root.mkdir()
    env = _external_audit_env(tmp_path)
    result = _external_architecture(root, env)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report['sha'] == 'unknown' and report['module_map']['top_level_code_dirs'] == 'not_detected'
    assert 'acceptance_criteria' not in report
    assert not list(root.iterdir())


@pytest.mark.critical_path
def test_external_audit_preserves_git_files_modes_and_outside_witness(external_audit_project, tmp_path):
    root, env = external_audit_project
    outside = tmp_path / 'owner-witness.txt'
    outside.write_bytes(b'outside owner bytes\r\n')
    (root / 'src/app.py').write_text('from pathlib import Path\nPath(' + repr(str(outside))
                                     + ').write_bytes(b"executed")\n', encoding='utf-8')
    before = _audit_inventory(tmp_path)
    result = _external_architecture(root, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)['module_map']['top_level_code_dirs']['src'] == 1
    assert _audit_inventory(tmp_path) == before

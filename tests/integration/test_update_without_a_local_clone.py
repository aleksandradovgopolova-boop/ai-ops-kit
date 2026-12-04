"""Репозиторий обновляется, не имея клона кита рядом.

ПОВОД — ЗАМЕР (аудит 19.08.2026). `installer/ai_ops.py` в поставку не едет — он обновляет сам кит,
и ставить его в дочку значило бы дать ей себя же обновлять. Из-за этого `./ai-ops update` без клона
по конвенции (`~/ai-ops-kit` или `AI_OPS_HOME`) отвечал «исходник рядом не найден»: чтобы
обновиться, чужая команда была обязана воспроизвести раскладку каталогов автора.

При этом адрес кита у дочки ЕСТЬ — `parent.source` в `.ai-ops.yaml`, и ежедневный workflow ровно им
и пользуется. Одна и та же операция умела делаться машиной и не умела руками.

Тест идёт полным путём владельца на НАСТОЯЩЕЙ установке: локальный bare-репозиторий играет роль
адреса кита, `HOME` подменён на пустой каталог — именно так воспроизводится «клона по конвенции не
существует».

Проверяется не только успех, но и три границы, каждая из которых уже была дефектом:
  * сеть не молчаливая — адрес и временный каталог названы человеку;
  * временный клон убран (переменная, поставленная в подстановке команды, наружу не выходит —
    первая редакция оставляла клон на диске после каждой команды);
  * политика `update_policy: pr` соблюдена: обновление подготовлено в ветке, а не применено на
    месте (класс F-022, стоивший поля).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PKG_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = PKG_ROOT / "installer" / "ai_ops.py"


def _git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=str(cwd) if cwd else None,
                          capture_output=True, text=True, check=True)


@pytest.fixture()
def stage(tmp_path):
    """Адрес кита (bare-клон рабочего дерева) + дочка, отставшая на выпуск, + пустой HOME."""
    remote = tmp_path / "kit.git"
    _git("clone", "--quiet", "--bare", str(PKG_ROOT), str(remote))

    child = tmp_path / "child"
    (child / "src").mkdir(parents=True)
    (child / "src" / "app.ts").write_text("export const a = 1\n", encoding="utf-8")
    _git("init", "-q", str(child))
    _git("config", "user.email", "t@t.t", cwd=child)
    _git("config", "user.name", "t", cwd=child)
    _git("add", "-A", cwd=child)
    _git("commit", "-qm", "init", cwd=child)

    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path / "nohome"),
           "PYTHONDONTWRITEBYTECODE": "1"}
    (tmp_path / "nohome").mkdir()
    r = subprocess.run([sys.executable, str(INSTALLER), "init", str(child)],
                       cwd=str(child), capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr

    cfg = child / ".ai-ops.yaml"
    text = cfg.read_text(encoding="utf-8")
    import re
    text = re.sub(r"(^\s*source:\s*)\S+", rf"\g<1>{remote}", text, count=1, flags=re.M)
    # Отстаём на выпуск, иначе обновлять нечего и путь не проверяется.
    text = re.sub(r"(^\s*installed_version:\s*)\S+", r"\g<1>0.0.1", text, count=1, flags=re.M)
    # Тест — про МЕХАНИЗМ фетча по адресу, не про совместимость версий: диапазон делаем
    # всеядным, чтобы guard allowed_version_range (который в 4.0 отделяет major осознанно) не
    # ловил здесь версию, которую отдаёт удалённый адрес (последний тег кита, каким бы он ни был).
    if re.search(r"^\s*allowed_version_range:", text, flags=re.M):
        text = re.sub(r'(^\s*allowed_version_range:\s*).*$', r'\g<1>">=0.0.1 <999.0.0"',
                      text, count=1, flags=re.M)
    # Тест — про МЕХАНИЗМ фетча кита по адресу, не про выбор канала. `init` пишет в дочку
    # `update_channel` = канал текущего пакета; закрепляем `qualification`, потому что именно у
    # него в фикстуре есть резолвимый тег (bare-клон несёт исторические теги, все qualification).
    # Иначе тест ломается всякий раз, когда сам пакет зарабатывает новый канал (сейчас — stable).
    text = re.sub(r"(^\s*update_channel:\s*)\S+", r"\g<1>qualification",
                  text, count=1, flags=re.M)
    cfg.write_text(text, encoding="utf-8")
    _git("add", "-A", cwd=child)
    _git("commit", "-qm", "ai-ops init", cwd=child)
    return child, env, tmp_path


@pytest.mark.slow
def test_update_fetches_the_kit_by_its_declared_address(stage):
    child, env, tmp_path = stage
    assert not (Path(env["HOME"]) / "ai-ops-kit").exists(), "клон рядом всё-таки есть — проверка не о том"
    env = {**env, "AI_OPS_PYTHON": sys.executable}

    tmp_before = {p.name for p in Path(tempdir()).glob("tmp.*")}
    r = subprocess.run(["./ai-ops", "update"], cwd=str(child), capture_output=True, text=True,
                       env=env, timeout=900)
    out = r.stdout + r.stderr

    assert "исходник рядом не найден" not in out, out[-800:]
    assert "беру по адресу из .ai-ops.yaml" in out, out[-800:]      # сеть не молчаливая
    assert r.returncode == 0, out[-1200:]

    # ПОЛИТИКА СОБЛЮДЕНА: `pr` -> подготовлено в ветке, а не применено на месте (класс F-022).
    assert "В ВЕТКЕ" in out or "не применено" in out, out[-800:]

    # ВРЕМЕННЫЙ КЛОН УБРАН. Первая редакция ставила путь в переменную ВНУТРИ подстановки команды —
    # то есть в подоболочке, — и наружу он не выходил; клон оставался на диске после каждого вызова.
    tmp_after = {p.name for p in Path(tempdir()).glob("tmp.*")}
    assert tmp_after <= tmp_before, f"временный клон не убран: {sorted(tmp_after - tmp_before)}"


@pytest.mark.slow
def test_an_unreachable_address_says_so_and_does_not_pretend(stage):
    """Недостижимый адрес — названная причина, а не «кита рядом нет»."""
    child, env, tmp_path = stage
    cfg = child / ".ai-ops.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(
        str(tmp_path / "kit.git"), str(tmp_path / "nope.git")), encoding="utf-8")

    r = subprocess.run(["./ai-ops", "update"], cwd=str(child), capture_output=True, text=True,
                       env={**env, "AI_OPS_PYTHON": sys.executable}, timeout=600)
    out = r.stdout + r.stderr
    assert r.returncode != 0
    assert "не удалось склонировать" in out, out[-600:]
    assert "исходник рядом не найден" not in out, (
        "конкретная причина заменена общей — человеку нечего чинить:\n" + out[-600:])


def tempdir() -> str:
    import tempfile
    return tempfile.gettempdir()


@pytest.fixture(autouse=True)
def _require_git():
    if shutil.which("git") is None:
        pytest.skip("нужен git")


@pytest.mark.parametrize("version,allows_update", [("4.9.9", False), ("4.15.0", True), ("4.100.0", True)])
def test_installed_wrapper_checks_home_clone_before_execution(stage, version, allows_update):
    import yaml

    child, env, _ = stage
    cfg = child / ".ai-ops.yaml"
    settings = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    settings["parent"]["installed_version"] = "4.15.0"
    cfg.write_text(yaml.safe_dump(settings, allow_unicode=True), encoding="utf-8")
    kit = Path(env["HOME"]) / "ai-ops-kit"
    (kit / "installer").mkdir(parents=True)
    (kit / "VERSION").write_text(version, encoding="utf-8")
    (kit / "installer/ai_ops.py").write_text("from pathlib import Path\nPath('invoked').touch()\n", encoding="utf-8")
    _git("init", "-q", cwd=kit)
    _git("-c", "user.email=t@t.t", "-c", "user.name=t", "commit", "--allow-empty", "-qm", "source", cwd=kit)
    sha = _git("rev-parse", "HEAD", cwd=kit).stdout.strip()
    before = _git("show-ref", cwd=child).stdout
    result = subprocess.run(["./ai-ops", "update", "--force"], cwd=child, capture_output=True,
                            env={**env, "AI_OPS_PYTHON": sys.executable, "PYTHONUTF8": "0",
                                 "PYTHONIOENCODING": "cp1252"})
    assert result.returncode == (0 if allows_update else 2), result.stderr
    diagnostic = result.stderr.decode("utf-8")
    assert all(s in diagnostic for s in ("Источник обновления", str(kit), version, sha))
    if not allows_update:
        assert "привело бы к откату" in diagnostic
    assert (child / "invoked").exists() == allows_update
    assert before == _git("show-ref", cwd=child).stdout


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_update_help_never_starts_an_update(tmp_path, flag):
    wrapper = PKG_ROOT / "templates/runtime/ai-ops-entry.sh"
    for command in (["sh", str(wrapper)], [sys.executable, str(INSTALLER)]):
        result = subprocess.run([*command, "update", flag], cwd=tmp_path, capture_output=True, text=True)
        assert result.returncode == 0
        assert "Использование" in result.stdout
        assert list(tmp_path.iterdir()) == []


@pytest.mark.slow
def test_head_of_the_kit_is_not_executed_before_the_tag_is_chosen(stage):
    """#1638 (ревью 4.15.0, R8): ревизию под канал выбирает код ВЫПУСКА, а не HEAD ветки по умолчанию.

    Было: обёртка клонировала кит и звала `resolve-ref` установщиком из HEAD — непроверенный код
    исполнялся до того, как выбран тег. Здесь HEAD адреса «отравлен»: его установщик при любом
    запуске оставляет метку. Канал `qualification` выбирает тег — метки быть не должно.
    """
    child, env, tmp_path = stage
    remote, work, marker = tmp_path / "kit.git", tmp_path / "kit-work", tmp_path / "head-executed"
    _git("clone", "-q", str(remote), str(work))   # HEAD рабочего дерева кита в CI бывает отделён
    installer = work / "installer" / "ai_ops.py"
    installer.write_text(f"from pathlib import Path as _P\n_P({str(marker)!r}).write_text('HEAD')\n"
                         + installer.read_text(encoding="utf-8"), encoding="utf-8")
    _git("-c", "user.email=t@t.t", "-c", "user.name=t", "commit", "-qam", "непроверенный HEAD", cwd=work)
    _git("push", "-q", "origin", "HEAD:refs/heads/poisoned", cwd=work)
    _git("symbolic-ref", "HEAD", "refs/heads/poisoned", cwd=remote)   # ветка по умолчанию адреса

    r = subprocess.run(["./ai-ops", "update"], cwd=str(child), capture_output=True, text=True,
                       env={**env, "AI_OPS_PYTHON": sys.executable}, timeout=900)
    out = r.stdout + r.stderr
    assert "канал 'qualification' -> v" in out, out[-800:]
    assert not marker.exists(), "код HEAD исполнен до выбора тега:\n" + out[-800:]


def test_installed_wrapper_leaves_an_explicit_downgrade_to_the_core(stage):
    """#1638: `--allow-downgrade` — осознанный откат; решение принимает ядро, обёртка не отказывает."""
    import yaml

    child, env, _ = stage
    cfg = child / ".ai-ops.yaml"
    settings = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    settings["parent"]["installed_version"] = "4.15.0"
    cfg.write_text(yaml.safe_dump(settings, allow_unicode=True), encoding="utf-8")
    kit = Path(env["HOME"]) / "ai-ops-kit"
    (kit / "installer").mkdir(parents=True)
    (kit / "VERSION").write_text("4.9.9", encoding="utf-8")
    (kit / "installer/ai_ops.py").write_text("from pathlib import Path\nPath('invoked').touch()\n", encoding="utf-8")
    result = subprocess.run(["./ai-ops", "update", "--allow-downgrade"], cwd=child, capture_output=True,
                            text=True, env={**env, "AI_OPS_PYTHON": sys.executable})
    assert result.returncode == 0, result.stderr
    assert "привело бы к откату" not in result.stderr
    assert (child / "invoked").exists()

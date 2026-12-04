"""Кит спрашивает участника команды, собирать ли выпуски автоматически (#1548).

Автовыпуск ставит тег и GitHub Release от имени проекта, поэтому включает его человек: кит задаёт
вопрос после установки и обновления, пока решения нет, а `./ai-ops auto-release yes|no` записывает
ответ, не трогая остальной `.ai-ops.yaml`.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from _installer_helpers import _make_child_repo
from ai_ops_kit.lifecycle import child_doctor

pytestmark = [pytest.mark.unit]

KIT = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
CONFIG = """# конфиг владельца — комментарии должны пережить запись
project:
  name: demo  # имя
parent:
  installed_version: 4.17.0
"""


def _cfg(tmp_path, text=CONFIG):
    (tmp_path / ".ai-ops.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def test_question_is_asked_until_the_member_decides(tmp_path):
    root = _cfg(tmp_path)
    assert child_doctor.release_offer(root) == child_doctor.RELEASE_QUESTION
    assert "./ai-ops auto-release yes" in child_doctor.RELEASE_QUESTION and "больше не спрошу" in child_doctor.RELEASE_QUESTION
    child_doctor.record_release(root, False)
    assert child_doctor.release_offer(root) is None
    child_doctor.record_release(root, True)
    assert child_doctor.release_offer(root) is None and child_doctor.release_decision(root) is True


def test_answer_keeps_owner_comments_and_other_keys(tmp_path):
    root = _cfg(tmp_path)
    child_doctor.record_release(root, True)
    text = (root / ".ai-ops.yaml").read_text(encoding="utf-8")
    assert text.startswith(CONFIG) and "# имя" in text
    data = yaml.safe_load(text)
    assert data["release"] == {"enabled": True} and data["project"]["name"] == "demo"


@pytest.mark.parametrize("block", [
    "release:\n  enabled: false  # решили позже\n  checks: [make test]\n",
    "release:\n  checks: [make test]\n",
    "release:  # автовыпуск\n  version_file: VERSION\nother: 1\n",
])
def test_existing_release_block_is_edited_in_place(tmp_path, block):
    root = _cfg(tmp_path, CONFIG + block)
    child_doctor.record_release(root, True)
    data = yaml.safe_load((root / ".ai-ops.yaml").read_text(encoding="utf-8"))
    assert data["release"]["enabled"] is True
    assert {k: v for k, v in data["release"].items() if k != "enabled"} == {
        k: v for k, v in (yaml.safe_load(CONFIG + block)["release"] or {}).items() if k != "enabled"}
    assert (root / ".ai-ops.yaml").read_text(encoding="utf-8").count("release:") == 1


def test_unrecognised_layout_is_refused_and_file_left_as_was(tmp_path):
    root = _cfg(tmp_path, CONFIG + "release: {checks: [make test]}\n")
    before = (root / ".ai-ops.yaml").read_bytes()
    with pytest.raises(ValueError):
        child_doctor.record_release(root, True)
    assert (root / ".ai-ops.yaml").read_bytes() == before


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="обёртка ./ai-ops — sh-скрипт; на Windows её зовёт Git Bash")
def test_install_asks_and_the_wrapper_records_the_answer(tmp_path):
    root = _make_child_repo(tmp_path / "child")
    r = subprocess.run([sys.executable, str(KIT / "installer" / "ai_ops.py"), "init", "."], cwd=root,
                       env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    assert "Собирать выпуски проекта автоматически?" in r.stdout, r.stdout[-2000:]
    auto = [c for c in child_doctor.assess(root)["checks"] if c["check"] == "автовыпуск"]
    assert auto and "не решено" in auto[0]["detail"], auto

    sh = shutil.which("sh")
    ask = subprocess.run([sh, "./ai-ops", "auto-release"], cwd=root, env=ENV, capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert ask.returncode == 0 and "Собирать выпуски" in ask.stdout, ask.stdout + ask.stderr
    yes = subprocess.run([sh, "./ai-ops", "auto-release", "yes"], cwd=root, env=ENV, capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert yes.returncode == 0 and "Автовыпуск включён" in yes.stdout, yes.stdout + yes.stderr
    assert child_doctor.release_decision(root) is True and child_doctor.release_offer(root) is None
    auto = [c for c in child_doctor.assess(root)["checks"] if c["check"] == "автовыпуск"]
    assert auto[0]["detail"] == "включён", auto

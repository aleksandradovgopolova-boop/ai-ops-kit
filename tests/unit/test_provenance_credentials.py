"""Токен из адреса клона кита не попадает в файлы дочки (#1632, ревью 4.15.0, R6).

Если кит склонирован по адресу `https://<user>:<token>@github.com/...`, `source_identity` писал
этот адрес в `.ai/managed/.provenance.json` как есть, а файл коммитится в каждую дочку. Соседний
`parent_source` учётные данные уже вычищал — теперь оба идут через одну функцию.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PKG / "installer"))

FAKE = "ghp_" + "0" * 36   # синтетическое значение формата токена, не настоящий секрет


@pytest.mark.parametrize("url, expected", [
    (f"https://user:{FAKE}@github.com/o/kit.git", "https://github.com/o/kit.git"),
    (f"https://{FAKE}@github.com/o/kit.git", "https://github.com/o/kit.git"),
    (f"http://x-access-token:{FAKE}@example.test/kit", "http://example.test/kit"),
    (f"git+https://user:{FAKE}@github.com/o/kit.git", "git+https://github.com/o/kit.git"),
    ("ssh://git@github.com/o/kit.git", "ssh://github.com/o/kit.git"),
    ("git@github.com:o/kit.git", "git@github.com:o/kit.git"),        # scp-форма: имя, не секрет
    ("https://github.com/o/kit.git\n", "https://github.com/o/kit.git"),
    ("", None),
    (None, None),
])
def test_public_git_url_drops_userinfo(url, expected):
    from ai_ops import public_git_url
    assert public_git_url(url) == expected


def test_source_identity_never_returns_credentials(tmp_path):
    for args in (["init", "-q", "-b", "main"], ["remote", "add", "origin", f"https://u:{FAKE}@github.com/o/kit.git"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    from ai_ops import source_identity
    src = source_identity(tmp_path)
    assert src["origin"] == "https://github.com/o/kit.git"
    assert FAKE not in json.dumps(src)


def _provenance(managed, origin):
    managed.mkdir(parents=True, exist_ok=True)
    (managed / ".provenance.json").write_text(json.dumps(
        {"source": origin, "source_identity": {"origin": origin}}), encoding="utf-8")


def test_doctor_detects_credentials_left_by_old_versions(tmp_path):
    from ai_ops import provenance_has_credentials
    _provenance(tmp_path / "old", f"https://u:{FAKE}@github.com/o/kit.git")
    _provenance(tmp_path / "clean", "https://github.com/o/kit.git")
    assert provenance_has_credentials(tmp_path / "old") is True
    assert provenance_has_credentials(tmp_path / "clean") is False
    assert provenance_has_credentials(tmp_path / "missing") is False
    doctor = (PKG / "installer" / "doctor.py").read_text(encoding="utf-8")
    assert "_doctor_provenance_clean(_dprint)" in doctor, "doctor не сообщает о старом provenance"


def test_parent_source_and_provenance_share_one_redaction():
    """Две копии регулярки уже разошлись бы: одна чистила только http(s), другая — ничего."""
    delivery = (PKG / "installer" / "delivery_ops.py").read_text(encoding="utf-8")
    state = (PKG / "installer" / "managed_state.py").read_text(encoding="utf-8")
    assert "public_git_url(" in delivery and "public_git_url(" in state
    assert "[^/@]*@" not in delivery

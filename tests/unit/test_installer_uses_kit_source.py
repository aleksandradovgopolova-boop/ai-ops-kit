"""Update дочки исполняет код НОВОЙ версии и проверяет дочку её же managed-кодом (02.12.2026).

`./ai-ops` дочки кладёт её `.ai/managed` первым в PYTHONPATH. Из-за этого установщик доставлял хуки по
старому `ai_ops_kit`, а smoke-валидаторы при `update_policy: pr` сверяли временную копию со старым
managed исходного checkout'а. После #1621 обновление ИИ-Среды откатывалось целиком.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
INSTALLER = KIT / "installer" / "ai_ops.py"


def _stub_package(root, marker):
    package = root / "ai_ops_kit"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(f"MARK = {marker!r}\n", encoding="utf-8")
    return root


def test_installer_imports_ai_ops_kit_from_the_kit_not_from_child_managed(tmp_path):
    stale = _stub_package(tmp_path / "child" / ".ai" / "managed", "stale-child")
    code = ("import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('ai_ops', {str(INSTALLER)!r})\n"
            "module = importlib.util.module_from_spec(spec); sys.modules['ai_ops'] = module\n"
            "spec.loader.exec_module(module)\n"
            "module._prefer_package_source()\n"
            "import ai_ops_kit; print(ai_ops_kit.__file__)\n")
    env = dict(os.environ, PYTHONPATH=str(stale))
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            env=env, cwd=tmp_path, timeout=60)
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()).resolve().is_relative_to(KIT.resolve()), result.stdout


def test_installer_run_as_file_prefers_package_source_before_main():
    source = INSTALLER.read_text(encoding="utf-8")
    entry = source[source.index('if __name__ == "__main__":'):]
    assert entry.index("_prefer_package_source()") < entry.index("main(sys.argv)")


def test_smoke_validators_check_the_child_with_its_own_managed(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("installer_kit_source_under_test", INSTALLER)
    ai_ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ai_ops)
    child = _stub_package(tmp_path / "wt" / ".ai" / "managed", "updated-copy")
    stale = _stub_package(tmp_path / "checkout" / ".ai" / "managed", "original-checkout")
    validators = tmp_path / "ci"
    validators.mkdir()
    (validators / "check_mark.py").write_text(
        "import ai_ops_kit, sys\nsys.exit(0 if ai_ops_kit.MARK == 'updated-copy' else 1)\n", encoding="utf-8")
    monkeypatch.setattr(ai_ops, "CI", validators)
    monkeypatch.setattr(ai_ops, "MANAGED", child)
    monkeypatch.setenv("PYTHONPATH", str(stale))
    assert ai_ops._core().run_validators([["check_mark.py"]]) == [{"check": "check_mark.py", "status": "pass", "returncode": 0}]

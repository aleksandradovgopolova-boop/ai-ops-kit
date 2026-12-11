"""Гранулярные тесты ui_evidence_collect (мигрировано из test_ui_evidence_collect_selftest.py).

Каждое поведение — отдельный именованный тест с настоящим assert.
"""
from __future__ import annotations

import tempfile

import pytest

from ai_ops_kit.ui.ui_evidence_collect import (
    Path,
    collect,
    detect_ui_profile,
    is_static_html_ui,
    is_ui_stack,
    json,
)


@pytest.mark.unit
class TestIsUiStack:
    def test_python_only_not_ui(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "pyproj").mkdir()
            assert is_ui_stack(root) is False

    def test_package_json_with_storybook_is_ui(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(json.dumps({
                "scripts": {"ui-evidence": "bash scripts/ui-evidence.sh"},
                "devDependencies": {"@storybook/react-vite": "^8"}}), encoding="utf-8")
            assert is_ui_stack(root) is True
            assert detect_ui_profile(root) == "storybook"

    def test_package_json_without_storybook_not_ui(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(json.dumps({"dependencies": {"react": "^18"}}), encoding="utf-8")
            assert is_ui_stack(root) is False

    def test_bare_html_without_profile_not_ui(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "dashboard.html").write_text("<html></html>", encoding="utf-8")
            (root / "tools").mkdir()
            (root / "tools" / "check-x.mjs").write_text("//", encoding="utf-8")
            assert is_static_html_ui(root) is False
            assert is_ui_stack(root) is False

    def test_static_html_profile_is_ui(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".ai").mkdir()
            (root / ".ai" / "repository-profile.yaml").write_text(
                "schema_version: 1\nkind: repository-profile\nstatus: draft\n",
                encoding="utf-8",
            )
            (root / "dashboard.html").write_text("<html></html>", encoding="utf-8")
            (root / "tools").mkdir()
            (root / "tools" / "browser-harness.mjs").write_text("//", encoding="utf-8")
            assert is_static_html_ui(root) is True
            assert detect_ui_profile(root) == "static-html"
            assert is_ui_stack(root) is True


@pytest.mark.unit
class TestCollect:
    def test_collect_without_npm_meta_written(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(json.dumps({
                "scripts": {"ui-evidence": "bash scripts/ui-evidence.sh"},
                "devDependencies": {"@storybook/react-vite": "^8"}}), encoding="utf-8")
            res = collect(root, "abc123def", run_npm=False)
            assert res["skipped"] is False

    def test_meta_commit_sha_binding(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(json.dumps({
                "scripts": {"ui-evidence": "bash scripts/ui-evidence.sh"},
                "devDependencies": {"@storybook/react-vite": "^8"}}), encoding="utf-8")
            collect(root, "abc123def", run_npm=False)
            meta = json.loads((root / ".ai" / "ui-evidence" / "meta.json").read_text(encoding="utf-8"))
            assert meta["commit_sha"] == "abc123def"

    def test_collect_without_commit_sha_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(json.dumps({
                "scripts": {"ui-evidence": "bash scripts/ui-evidence.sh"},
                "devDependencies": {"@storybook/react-vite": "^8"}}), encoding="utf-8")
            assert collect(root, None, run_npm=False)["skipped"] is True

    def test_static_html_imports_trusted_report_and_binds_sha(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".ai").mkdir()
            (root / ".ai" / "repository-profile.yaml").write_text(
                "schema_version: 1\nkind: repository-profile\nstatus: draft\n"
                "ui_evidence:\n  profile: static-html\n",
                encoding="utf-8",
            )
            (root / "index.html").write_text("<html></html>", encoding="utf-8")
            (root / "tools").mkdir()
            (root / "tools" / "check-overview.mjs").write_text("//", encoding="utf-8")
            evidence = root / ".ai" / "ui-evidence"
            evidence.mkdir(parents=True, exist_ok=True)
            (evidence / "download-content.json").write_text(
                json.dumps({"scenario": "overview-export", "status": "pass"}),
                encoding="utf-8",
            )
            res = collect(root, "deadbeef", run_npm=False)
            assert res["skipped"] is False
            assert res["profile"] == "static-html"
            assert "import-static-reports" in res["ran"]
            assert any(p.endswith("download-content.json") for p in res["imported"])
            meta = json.loads((evidence / "meta.json").read_text(encoding="utf-8"))
            assert meta["commit_sha"] == "deadbeef"
            assert meta["profile"] == "static-html"

    def test_static_html_without_report_records_error_not_fabricated_pass(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".ai").mkdir()
            (root / ".ai" / "repository-profile.yaml").write_text(
                "schema_version: 1\nkind: repository-profile\nstatus: draft\n",
                encoding="utf-8",
            )
            (root / "app.html").write_text("<html></html>", encoding="utf-8")
            (root / "tools").mkdir()
            (root / "tools" / "check.py").write_text("#", encoding="utf-8")
            res = collect(root, "abc", run_npm=False)
            assert res["skipped"] is False
            assert res["imported"] == []
            assert res["errors"]
            assert "нет доверенного отчёта" in res["errors"][0]

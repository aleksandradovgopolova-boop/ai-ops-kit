"""Гранулярные тесты ui_evidence_collect (мигрировано из test_ui_evidence_collect_selftest.py).

Каждое поведение — отдельный именованный тест с настоящим assert.
"""
from __future__ import annotations

import tempfile

import pytest

from ai_ops_kit.ui.storybook_adapter import build_bundle, evidence_for_gate
from ai_ops_kit.ui.ui_evidence_collect import (
    Path,
    collect,
    detect_ui_profile,
    is_static_html_ui,
    is_ui_stack,
    json,
    write_meta,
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

    def _static_root(self, td):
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
        return root, evidence

    def test_static_html_imports_trusted_report_and_binds_same_revision(self):
        with tempfile.TemporaryDirectory() as td:
            root, evidence = self._static_root(td)
            proven = {"commit_sha": "deadbeef", "browser_executions": 1}
            (evidence / "download-content.json").write_text(
                json.dumps({"scenario": "overview-export", "status": "pass", **proven}),
                encoding="utf-8",
            )
            (evidence / "visual.json").write_text(
                json.dumps({"status": "pass", "changed": 0, **proven}),
                encoding="utf-8",
            )
            res = collect(root, "deadbeef", run_npm=False)
            assert res["skipped"] is False
            assert res["profile"] == "static-html"
            assert res["bound"] is True
            assert "import-static-reports" in res["ran"]
            assert any(p.endswith("download-content.json") for p in res["imported"])
            meta = json.loads((evidence / "meta.json").read_text(encoding="utf-8"))
            assert meta["commit_sha"] == "deadbeef"
            assert meta["profile"] == "static-html"
            gates = evidence_for_gate(build_bundle(root), expected_sha="deadbeef")
            assert gates["visual_regression"]["deterministic_status"] == "pass"

    def test_static_html_does_not_rebind_previous_revision_without_new_run(self):
        sha_a = "a" * 40
        sha_b = "b" * 40
        with tempfile.TemporaryDirectory() as td:
            root, evidence = self._static_root(td)
            report = {
                "status": "pass",
                "total": 2,
                "passed": 2,
                "commit_sha": sha_a,
                "browser_executions": 1,
            }
            (evidence / "interaction.json").write_text(json.dumps(report), encoding="utf-8")
            (evidence / "visual.json").write_text(
                json.dumps({"status": "pass", "changed": 0, "commit_sha": sha_a,
                            "browser_executions": 1}),
                encoding="utf-8",
            )
            (evidence / "meta.json").write_text(
                json.dumps({"commit_sha": sha_a, "collected_by": "ui_evidence_collect",
                            "profile": "static-html"}),
                encoding="utf-8",
            )
            before = (evidence / "meta.json").read_bytes()
            res = collect(root, sha_b, run_npm=False)
            assert res["bound"] is False
            assert res["imported"]
            assert (evidence / "meta.json").read_bytes() == before
            meta = json.loads((evidence / "meta.json").read_text(encoding="utf-8"))
            assert meta["commit_sha"] == sha_a
            bundle = build_bundle(root)
            assert bundle["commit_sha"] == sha_a
            gates = evidence_for_gate(bundle, expected_sha=sha_b)
            assert gates["visual_regression"]["deterministic_status"] == "not_run"
            assert gates["visual_regression"]["unbound"] is True

    def test_static_html_unknown_provenance_does_not_bind_requested_revision(self):
        with tempfile.TemporaryDirectory() as td:
            root, evidence = self._static_root(td)
            (evidence / "interaction.json").write_text(
                json.dumps({"status": "pass", "total": 1, "passed": 1}),
                encoding="utf-8",
            )
            (evidence / "visual.json").write_text(
                json.dumps({"status": "pass", "changed": 0, "browser_executions": 0}),
                encoding="utf-8",
            )
            res = collect(root, "b" * 40, run_npm=False)
            assert res["bound"] is False
            assert not (evidence / "meta.json").exists()
            bundle = build_bundle(root)
            gates = evidence_for_gate(bundle, expected_sha="b" * 40)
            assert gates["visual_regression"]["deterministic_status"] == "not_run"

    def test_static_html_rewritten_meta_does_not_close_gate_for_foreign_report(self):
        sha_a = "a" * 40
        sha_b = "b" * 40
        with tempfile.TemporaryDirectory() as td:
            root, evidence = self._static_root(td)
            (evidence / "visual.json").write_text(
                json.dumps({
                    "status": "pass",
                    "changed": 0,
                    "commit_sha": sha_a,
                    "browser_executions": 1,
                }),
                encoding="utf-8",
            )
            write_meta(root, sha_b, profile="static-html")
            res = collect(root, sha_b, run_npm=False)
            assert res["bound"] is False
            meta = json.loads((evidence / "meta.json").read_text(encoding="utf-8"))
            assert meta["commit_sha"] == sha_b
            gates = evidence_for_gate(build_bundle(root), expected_sha=sha_b)
            assert gates["visual_regression"]["deterministic_status"] == "not_run"
            assert gates["visual_regression"]["unbound"] is True

    def test_static_html_disagreeing_report_revisions_do_not_close_gate(self):
        sha_a = "a" * 40
        sha_b = "b" * 40
        with tempfile.TemporaryDirectory() as td:
            root, evidence = self._static_root(td)
            (evidence / "interaction.json").write_text(
                json.dumps({
                    "status": "pass",
                    "total": 1,
                    "passed": 1,
                    "commit_sha": sha_a,
                    "browser_executions": 1,
                }),
                encoding="utf-8",
            )
            (evidence / "visual.json").write_text(
                json.dumps({
                    "status": "pass",
                    "changed": 0,
                    "commit_sha": sha_b,
                    "browser_executions": 1,
                }),
                encoding="utf-8",
            )
            write_meta(root, sha_b, profile="static-html")
            res = collect(root, sha_b, run_npm=False)
            assert res["bound"] is False
            meta = json.loads((evidence / "meta.json").read_text(encoding="utf-8"))
            assert meta["commit_sha"] == sha_b
            gates = evidence_for_gate(build_bundle(root), expected_sha=sha_b)
            assert gates["visual_regression"]["deterministic_status"] == "not_run"
            assert gates["visual_regression"]["unbound"] is True

    def test_static_html_zero_browser_runs_do_not_bind_even_on_same_revision(self):
        with tempfile.TemporaryDirectory() as td:
            root, evidence = self._static_root(td)
            (evidence / "visual.json").write_text(
                json.dumps({
                    "status": "pass",
                    "changed": 0,
                    "commit_sha": "deadbeef",
                    "browser_executions": 0,
                    "executed": True,
                }),
                encoding="utf-8",
            )
            res = collect(root, "deadbeef", run_npm=False)
            assert res["bound"] is False
            assert not (evidence / "meta.json").exists()
            gates = evidence_for_gate(build_bundle(root), expected_sha="deadbeef")
            assert gates["visual_regression"]["deterministic_status"] == "not_run"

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

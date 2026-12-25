"""Гранулярные тесты architecture_baseline (мигрировано из test_architecture_baseline_selftest.py).

Каждое поведение — отдельный именованный тест с настоящим assert.
"""
from __future__ import annotations

import tempfile

import pytest

from ai_ops_kit.engops.architecture_baseline import (
    AXES,
    _SKIP_DIRS,
    _iter_files,
    Path,
    analyze,
    check,
)


@pytest.mark.unit
class TestAnalyzeEmptyRepo:
    @pytest.fixture
    def baseline(self, tmp_path):
        return analyze(str(tmp_path), sha="deadbeef")

    def test_all_12_axes_present(self, baseline):
        assert all(ax in baseline for ax in AXES)

    def test_check_valid_on_empty_tree(self, baseline):
        assert check(baseline) == []

    def test_module_map_not_detected(self, baseline):
        assert baseline["module_map"]["top_level_code_dirs"] == "not_detected"

    def test_risk_for_missing_adr(self, baseline):
        assert any("ADR" in r for r in baseline["risks"])

    def test_sha_marked(self, baseline):
        assert baseline["sha"] == "deadbeef"


@pytest.mark.unit
class TestAnalyzeRealTree:
    @pytest.fixture
    def baseline(self, tmp_path):
        root = tmp_path
        (root / "src" / "features").mkdir(parents=True)
        (root / "src" / "shared").mkdir(parents=True)
        (root / "src" / "features" / "api.ts").write_text(
            "import { z } from 'zod';\nconst r = router.get('/x', () => {});\n", encoding="utf-8")
        (root / "src" / "shared" / "signals.py").write_text(
            "try:\n    logging.info(os.environ['KEY'])\nexcept Exception: retry()\n# @prisma/client\n"
            + " " * 30_000 + "graphql type Query", encoding="utf-8")
        (root / "src" / "shared" / "beyond_caps.py").write_text(
            " " * 20_001 + "sqlalchemy" + " " * 10_000 + "jwt metrics" + " " * 10_000
            + "router.get(", encoding="utf-8")
        (root / "package.json").write_text(
            '{"dependencies":{"anthropic":"^1","zod":"^3"},"devDependencies":{"vitest":"^1"}}',
            encoding="utf-8")
        (root / "migrations").mkdir()
        (root / "Dockerfile").write_text("FROM node", encoding="utf-8")
        return analyze(str(root), sha="abc123")

    def test_fsd_boundary_detected(self, baseline):
        assert "FSD (feature-sliced)" in baseline["boundaries"]["detected"]

    def test_node_deps_counted(self, baseline):
        assert baseline["dependencies"]["node"]["dependencies"] == 2

    def test_express_route_detected(self, baseline):
        assert baseline["api_surface"] == {"express route": 1, "graphql": 1}

    def test_migrations_detected(self, baseline):
        assert "migrations" in baseline["data_and_migrations"]["migration_dirs"]
        assert baseline["data_and_migrations"]["orm"] == ["prisma"]

    def test_anthropic_sdk_integration(self, baseline):
        assert "anthropic" in baseline["integrations"]["sdk_providers"]

    def test_dockerfile_in_deployment(self, baseline):
        assert "Dockerfile" in baseline["deployment"]["deploy_configs"]

    def test_input_validation_present(self, baseline):
        assert baseline["security_boundaries"] == {
            "authn_authz_present": False, "secrets_via_env": True, "input_validation_present": True}
        assert baseline["failure_modes"] == {"error_handling_present": True, "retry_or_timeout_present": True}
        assert baseline["observability"] == {"logging_present": True, "metrics_or_tracing_present": False}

    def test_check_valid_on_real_tree(self, baseline):
        assert check(baseline) == []
        root = Path(baseline["root"])
        for folder in ("a", "b", "a/deep", "b/deep", "a/node_modules", ".ai", "a/dist"):
            d = root / folder
            d.mkdir(parents=True)
            for i in range(4):
                (d / f"{i}.sql").write_text("", encoding="utf-8")
        # Compare with native rglob ordering, including the first-ten schema contract.
        original = [p for p in root.rglob("*") if p.is_file()
                    and not any(part in _SKIP_DIRS for part in p.relative_to(root).parts)]
        assert list(_iter_files(root)) == original
        assert analyze(root, sha="abc123")["data_and_migrations"]["schema_files"] == [
            str(p.relative_to(root)) for p in original if p.suffix == ".sql"][:10]


@pytest.mark.unit
class TestSecretsHonesty:
    def test_env_only_names_no_secret_values(self, tmp_path):
        (tmp_path / ".env.example").write_text(
            "ANTHROPIC_API_KEY=sk-REAL-SECRET-VALUE\nDB_URL=x\n", encoding="utf-8")
        b = analyze(str(tmp_path))
        names = b["integrations"].get("env_var_names", [])
        assert "ANTHROPIC_API_KEY" in names
        assert not any("sk-REAL" in str(x) for x in names)

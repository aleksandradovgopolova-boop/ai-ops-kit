"""Быстрый набор CI делится на группы по файлам: полно, без пересечений, ровно (2026-12-07)."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from ai_ops_kit.devtools import ci_shard

pytestmark = [pytest.mark.unit]

TESTS = Path(__file__).resolve().parents[1]
KIT = TESTS.parent

FILES = [f"tests/unit/test_{i:03d}.py" for i in range(60)]
WEIGHTS = {f: float((i * 37) % 50 + 1) for i, f in enumerate(FILES[:45])}   # 15 файлов без замера


@pytest.mark.parametrize("n", [1, 2, 3, 4, 7])
def test_every_file_lands_in_exactly_one_group(n):
    groups = ci_shard.assign(FILES, WEIGHTS, n)
    assert set(groups) == set(FILES)
    assert set(groups.values()) <= set(range(1, n + 1))


def test_groups_are_balanced_by_measured_time():
    groups = ci_shard.assign(FILES[:45], WEIGHTS, 4)
    load = [sum(WEIGHTS[f] for f, g in groups.items() if g == k) for k in range(1, 5)]
    assert max(load) <= 1.1 * sum(load) / 4, load


def test_a_new_file_does_not_move_measured_files():
    before = ci_shard.assign(FILES[:45], WEIGHTS, 4)
    after = ci_shard.assign(FILES[:45] + ["tests/unit/test_brand_new.py"], WEIGHTS, 4)
    assert {f: after[f] for f in before} == before


def test_assignment_ignores_input_order():
    assert ci_shard.assign(FILES, WEIGHTS, 4) == ci_shard.assign(list(reversed(FILES)), WEIGHTS, 4)


@pytest.mark.parametrize("bad", ["0/4", "5/4", "1/0", "x/4", "2"])
def test_bad_spec_is_refused(bad):
    with pytest.raises(ValueError):
        ci_shard.parse(bad)


def test_ci_groups_cover_every_shard_of_one_command():
    """Группы fast-K гонят одну команду и вместе покрывают 1..N: ни одна четверть не выпала."""
    scripts = sorted((KIT / ".github" / "ci-groups").glob("fast-*.sh"))
    cmds, specs = set(), []
    for s in scripts:
        line = next(ln for ln in s.read_text(encoding="utf-8").splitlines() if ln.startswith("python3 -m pytest"))
        m = re.search(r"--ci-shard (\d+)/(\d+)", line)
        assert m, f"{s.name}: нет --ci-shard"
        specs.append((int(m.group(1)), int(m.group(2))))
        cmds.add(line[:m.start()] + line[m.end():])
    assert len(cmds) == 1, f"группы fast-* гонят разные команды: {cmds}"
    n = specs[0][1]
    assert sorted(specs) == [(k, n) for k in range(1, n + 1)], specs


def test_real_collection_splits_into_disjoint_complete_groups(tmp_path):
    """Настоящий pytest: группы 1/2 и 2/2 вместе дают весь набор, без повторов."""
    target = "tests/unit/test_ci_shard.py"

    def collect(*extra):
        out = subprocess.run([sys.executable, "-m", "pytest", "--co", "-q", "-p", "no:cacheprovider",
                              target, "tests/unit/test_verification_tiers.py", *extra],
                             cwd=KIT, capture_output=True, text=True, timeout=300).stdout
        return sorted(ln for ln in out.splitlines() if "::" in ln)

    full = collect()
    parts = [collect("--ci-shard", f"{k}/2") for k in (1, 2)]
    assert full and all(parts)
    assert sorted(parts[0] + parts[1]) == full
    assert not set(parts[0]) & set(parts[1])

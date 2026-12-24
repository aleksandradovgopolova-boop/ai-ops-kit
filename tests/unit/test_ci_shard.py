"""Быстрый набор CI делится на группы по файлам: полно, без пересечений, ровно (2026-12-07)."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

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


def test_partition_resolves_each_file_once_and_preserves_order(pytestconfig, monkeypatch):
    hook = pytestconfig.pluginmanager.get_plugin(str(TESTS / "conftest.py"))
    assert hook is not None
    paths = [KIT / f for f in FILES[:3]] + [KIT.parent / "outside-fixture.py"]
    items = [SimpleNamespace(path=p, nodeid=str(i)) for i, p in enumerate(paths * 4)]
    rels = [str(paths[-1]) if p == paths[-1] else p.relative_to(KIT).as_posix() for p in paths]
    groups = ci_shard.assign(rels, ci_shard.load_weights(), 2)
    expected = [i for i in items if groups[rels[paths.index(i.path)]] == 1]
    rejected = [i for i in items if i not in expected]
    assert expected and rejected
    dropped = []
    config = SimpleNamespace(rootpath=KIT, hook=SimpleNamespace(pytest_deselected=lambda items: dropped.extend(items)))
    calls, resolve = [], Path.resolve

    def tracked(path, *args, **kwargs):
        calls.append(path)
        return resolve(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", tracked)
        hook._keep_ci_shard(config, items, "1/2")
    assert len(calls) == len(set(calls)) == len(paths) + 1  # root + each distinct file
    assert set(calls) == {KIT, *paths}
    assert items == expected and dropped == rejected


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

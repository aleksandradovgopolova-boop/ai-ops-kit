"""Conventional commit format for a git rev-range, skipping merge commits.

Updating a PR branch with ``git merge main`` adds merge commits whose subjects
are not conventional (`Merge branch …`). ``cz check --rev-range base..HEAD``
failed on those commits and blocked merges even when every authored commit was
valid (qualification/REPOSITORY-STATUS-2026-11-10.md).
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tomllib
from pathlib import Path


def _config_root(git_root: Path) -> Path:
    """Directory with ``pyproject.toml`` (kit root), not necessarily *git_root*."""
    kit_near_module = Path(__file__).resolve().parents[2]
    for base in (kit_near_module, git_root, Path.cwd()):
        for p in [base, *base.parents]:
            if (p / "pyproject.toml").is_file():
                return p
    raise FileNotFoundError("pyproject.toml не найден — конфиг ворот формата коммитов недоступен")


def _release_gates(config_root: Path) -> dict:
    data = tomllib.loads((config_root / "pyproject.toml").read_text(encoding="utf-8"))
    return data["tool"]["ai_ops"]["release_gates"]


def non_merge_hashes(rev_range: str, root: Path) -> list[str] | None:
    """Hashes in *rev_range* excluding merges. ``None`` if the range is invalid."""
    r = subprocess.run(
        ["git", "-C", str(root), "log", "--no-merges", "--format=%H", rev_range],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if r.returncode != 0:
        return None
    return [line.strip() for line in r.stdout.splitlines() if line.strip()]


def check_rev_range(
    rev_range: str,
    *,
    root: Path | None = None,
    cz_bin: str = "cz",
) -> int:
    """Run ``cz check`` on each non-merge commit in *rev_range*. Return cz/git exit code."""
    root = root or Path.cwd()
    gates = _release_gates(_config_root(root))
    empty_code = int(gates.get("commit_format_empty_range_code", 3))

    hashes = non_merge_hashes(rev_range, root)
    if hashes is None:
        return 2
    if not hashes:
        print(
            f"формат коммитов: в диапазоне {rev_range} нет не-merge коммитов — проверять нечего",
            flush=True,
        )
        return empty_code

    print(
        f"формат коммитов: диапазон {rev_range}, без merge: {len(hashes)} коммит(ов)",
        flush=True,
    )
    for commit in hashes:
        r = subprocess.run(
            [cz_bin, "check", "--rev-range", f"{commit}^..{commit}"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if r.returncode != 0:
            if r.stdout:
                print(r.stdout, end="", flush=True)
            if r.stderr:
                print(r.stderr, end="", file=sys.stderr, flush=True)
            return r.returncode
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Conventional commits in a range (no merges)")
    parser.add_argument("--rev-range", required=True, help="git rev-range, e.g. base..HEAD")
    parser.add_argument("--cwd", type=Path, default=None, help="repository root (default: cwd)")
    parser.add_argument("--cz", default="cz", help="commitizen CLI name/path")
    args = parser.parse_args(argv)
    root = args.cwd or Path.cwd()
    return check_rev_range(args.rev_range, root=root, cz_bin=args.cz)


if __name__ == "__main__":
    sys.exit(main())
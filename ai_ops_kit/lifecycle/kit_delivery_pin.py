"""Пин доставки кита в child-CI: версия + полный SHA, отзыв выпуска, fail-closed кэш.

ПОВОД — owner-review 2026-12-11 §5 / P0 supply chain (#1647): шаблоны дочки клонировали
ветку по умолчанию или кэшировали только по тегу. Сдвиг main или подмена кэша меняли код
проверки молча. Здесь — чистые проверки (stdlib + pyyaml), которые шаблоны зовут ПОСЛЕ
checkout на доверенный пин и которые тесты гоняют без GitHub Actions.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[.-][0-9A-Za-z.-]+)?$")


def read_version_file(kit_root: Path) -> str:
    text = (Path(kit_root) / "VERSION").read_text(encoding="utf-8")
    return "".join(text.split())


def full_sha(kit_root: Path) -> str:
    r = subprocess.run(
        ["git", "-C", str(kit_root), "rev-parse", "HEAD"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(f"не удалось получить SHA кита: {r.stderr.strip() or r.stdout.strip()}")
    sha = r.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError(f"ожидался полный SHA (40 hex), получено: {sha!r}")
    return sha


def exact_tag(kit_root: Path) -> str | None:
    r = subprocess.run(
        ["git", "-C", str(kit_root), "describe", "--tags", "--exact-match"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if r.returncode != 0:
        return None
    tag = r.stdout.strip()
    return tag or None


def load_revoked(registry_file: Path) -> set[str]:
    """Версии из registry/revoked-releases.yaml. Нет файла — пусто (старый пин без реестра)."""
    path = Path(registry_file)
    if not path.is_file():
        return set()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"повреждён список отзыва: {path}")
    out: set[str] = set()
    for item in data.get("revoked") or []:
        if not isinstance(item, dict):
            raise ValueError(f"повреждена запись отзыва в {path}")
        ver = item.get("version")
        if not isinstance(ver, str) or not ver.strip():
            raise ValueError(f"в отзыве нет version: {item!r}")
        out.add(ver.strip().lstrip("v"))
    return out


def assert_not_revoked(version: str, registry_file: Path) -> None:
    ver = version.strip().lstrip("v")
    if ver in load_revoked(registry_file):
        raise RuntimeError(
            f"выпуск v{ver} отозван (registry/revoked-releases.yaml) — поставка отказана"
        )


def verify_checkout(kit_root: Path, expected_version: str) -> str:
    """Сверить VERSION и exact-tag с объявленной версией; вернуть полный SHA.

    Несовпадение — исключение (fail-closed): молчаливый кэш/клон не имеет права выглядеть пином.
    """
    root = Path(kit_root)
    expected = expected_version.strip().lstrip("v")
    if not _VERSION_RE.fullmatch(expected):
        raise ValueError(f"ожидалась версия вида X.Y.Z, получено: {expected_version!r}")
    actual = read_version_file(root)
    if actual != expected:
        raise RuntimeError(
            f"VERSION кита {actual!r} не совпадает с объявленной {expected!r}"
        )
    tag = exact_tag(root)
    if tag is not None and tag != f"v{expected}":
        raise RuntimeError(
            f"тег checkout {tag!r} не совпадает с v{expected}"
        )
    return full_sha(root)


def cache_key(version: str, sha: str) -> str:
    """Ключ кэша self-hosted раннера: версия + полный SHA (сдвиг main не попадаёт в ключ)."""
    ver = version.strip().lstrip("v")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"в ключе кэша нужен полный SHA, получено: {sha!r}")
    return f"v{ver}-{sha}"


def assert_cache_matches(cache_root: Path, expected_version: str, expected_sha: str) -> None:
    """Кэш обязан совпасть с пином; иначе отказ (не «переклонировать с main»)."""
    root = Path(cache_root)
    if not root.is_dir():
        raise RuntimeError(f"кэша нет: {root}")
    sha = verify_checkout(root, expected_version)
    if sha != expected_sha:
        raise RuntimeError(
            f"кэш {root} содержит {sha}, ожидался пин {expected_sha} — отказ"
        )

"""Read-only внешний отчёт: цитата/свежесть не превращаются в приёмку (#1404).

Экспериментальный подинтент installer `audit result`. Не запускает код проекта,
не вызывает reviewer и не пишет отчёт в проверяемое дерево.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import yaml

from ai_ops_kit.checks import acceptance_result
from ai_ops_kit.engine import acceptance_verify

MAX_BYTES = 2_000_000
MAX_FILES = 5_000
MAX_TOTAL_BYTES = 32_000_000
MAX_CRITERIA = 200


class AuditInputError(ValueError):
    """Вход не позволяет сделать достоверный read-only отчёт."""


class _RequirementsLoader(yaml.SafeLoader):
    """SafeLoader с отказом вместо молчаливой потери повторного ключа."""

    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        keys = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in keys:
                    raise AuditInputError("повторный YAML-ключ в требованиях: " + str(key))
                keys.add(key)
            except TypeError as exc:
                raise AuditInputError("YAML-ключ требования должен быть скалярным") from exc
        return super().construct_mapping(node, deep=deep)


def _git(root, *args):
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1",
           "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}
    command = ["git", "--no-optional-locks", "--no-replace-objects", "-c", "core.fsmonitor=false", *args]
    try:
        run = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AuditInputError(f"Git недоступен: {type(exc).__name__}") from exc
    if run.returncode or len(run.stdout) > MAX_BYTES:
        raise AuditInputError("Git-вход не прочитан или превышает предел отчёта")
    return run.stdout


def _read(path):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
        raise AuditInputError(f"требуется обычный файл до {MAX_BYTES} bytes: {path.name}")
    flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(os.open(path, flags), "rb") as stream:
        actual = os.fstat(stream.fileno())
        if (not stat.S_ISREG(actual.st_mode) or actual.st_size > MAX_BYTES
                or (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino)):
            raise AuditInputError("тип/идентичность/размер файла изменились перед чтением")
        raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise AuditInputError("файл вырос за предел чтения")
        return raw


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _relative(root, source):
    name = str(source).replace("\\", "/")
    if (not name or name.startswith("/") or PureWindowsPath(name).drive
            or any(p in ("", ".", "..") for p in name.split("/"))):
        raise AuditInputError("source должен быть относительным путём внутри проекта")
    path = root / name
    if path.resolve() != path:
        raise AuditInputError("source содержит symlink или перенаправление")
    return path


def _snapshot(root):
    names = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    paths = sorted(set(names.decode("utf-8").strip("\0").split("\0")) - {""})
    if len(paths) > MAX_FILES:
        raise AuditInputError(f"больше {MAX_FILES} файлов — охват не подтверждён")
    files, total = {}, 0
    for name in paths:
        path = _relative(root, name)
        if not path.exists():
            files[name] = {"type": "missing"}
            continue
        info = path.lstat()
        raw = _read(path)
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise AuditInputError("превышен предел полного чтения проекта")
        blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        files[name] = {"mode": stat.S_IMODE(info.st_mode), "sha256": _digest(raw), "blob": blob}
    index = Path(_git(root, "rev-parse", "--git-path", "index").decode().strip())
    index = index if index.is_absolute() else root / index
    state = {"head": _git(root, "rev-parse", "HEAD").decode().strip(), "files": files,
             "index_sha256": _digest(_read(index)) if index.exists() else None,
             "raw_index_differs": _raw_index_differs(root, files)}
    return state, _digest(json.dumps(state, sort_keys=True).encode())


def _raw_index_differs(root, files):
    """Сырые bytes/modes, без status/clean-фильтров; EOL может дать консервативное отличие."""
    index, head = {}, {}
    for record in _git(root, "ls-files", "--stage", "-z").split(b"\0"):
        if record:
            metadata, name = record.split(b"\t", 1)
            mode, oid, stage = metadata.decode().split()
            if stage != "0":
                return True
            index[name.decode("utf-8")] = (mode, oid)
    for record in _git(root, "ls-tree", "-r", "-z", "HEAD").split(b"\0"):
        if record:
            metadata, name = record.split(b"\t", 1)
            mode, _, oid = metadata.decode().split()
            head[name.decode("utf-8")] = (mode, oid)
    if index != head or set(files) != set(index):
        return True
    return any(files[name].get("blob") != oid or
               ("100755" if files[name].get("mode", 0) & stat.S_IXUSR else "100644") != mode
               for name, (mode, oid) in index.items())


def _bounded_node(node):
    pending, seen, count = [(node, 0)], set(), 0
    while pending:
        value, depth = pending.pop()
        count += 1
        if count > 10_000 or depth > 50:
            raise AuditInputError("раздел критериев превышает предел структуры")
        if isinstance(value, (dict, list, tuple)):
            if id(value) in seen:
                raise AuditInputError("повторные YAML aliases в критериях не поддерживаются")
            seen.add(id(value))
            values = value.values() if isinstance(value, dict) else value
            pending.extend((child, depth + 1) for child in values)


def _named_criteria(node):
    """Явные {id, text} не перенумеровываются; смешанная форма не угадывается."""
    if not isinstance(node, list) or not any(isinstance(item, dict) and "id" in item for item in node):
        return None
    criteria, seen = [], set()
    for item in node:
        if not isinstance(item, dict):
            raise AuditInputError("явные критерии должны быть списком записей {id, text} без смешанных форм")
        cid, text = item.get("id"), item.get("text")
        if (not isinstance(cid, str) or not cid or cid != cid.strip() or len(cid) > 128
                or not all(char.isprintable() for char in cid)):
            raise AuditInputError("ID критерия должен быть непустой строкой до 128 символов без краевых пробелов и управляющих символов")
        if cid in seen:
            raise AuditInputError("повторный ID критерия: " + cid)
        if not isinstance(text, str) or not text.strip():
            raise AuditInputError("критерий " + cid + " требует непустой строковый text")
        seen.add(cid)
        criteria.append({"id": cid, "text": text.strip()})
    return criteria


def _criteria(path):
    raw = _read(path)
    text = raw.decode("utf-8")
    criteria = None
    if Path(path).suffix.lower() not in (".md", ".txt"):
        data = yaml.load(text, Loader=_RequirementsLoader)
        if not isinstance(data, dict) or not isinstance(data.get("sections"), dict):
            raise AuditInputError("ожидается SpecDelta.sections.acceptance_criteria или Markdown")
        node = data["sections"].get("acceptance_criteria")
        _bounded_node(node)
        criteria = _named_criteria(node)
        if criteria is None:
            text, problem = acceptance_verify._section_text(node)
            if problem:
                raise AuditInputError(problem)
    if criteria is None:
        criteria = acceptance_verify.parse_criteria(text)
    if len(criteria) > MAX_CRITERIA:
        raise AuditInputError(f"больше {MAX_CRITERIA} критериев — охват не подтверждён")
    return criteria, raw


def _evidence(root, path, criterion_ids, state):
    if path is None:
        return {}, "absent", None
    raw = _read(path)
    try:
        data = json.loads(raw)
    except RecursionError as exc:
        raise AuditInputError("слишком глубокий acceptance-result") from exc
    try:
        errors = acceptance_result.check(data, criterion_ids=criterion_ids)
    except (TypeError, AttributeError) as exc:
        raise AuditInputError("невалидная форма acceptance-result") from exc
    if errors:
        raise AuditInputError("невалидный acceptance-result: " + "; ".join(errors))
    revision = data.get("tested_revision")
    freshness = "unknown" if revision is None else "same_revision"
    if revision is not None and revision != state["head"]:
        freshness = "stale"
    hashes = data.get("artifact_hashes", {})
    if not isinstance(hashes, dict):
        raise AuditInputError("artifact_hashes должен быть mapping")
    for name, expected in hashes.items():
        _relative(root, name)
        actual = state["files"].get(name, {}).get("sha256")
        if actual is None or expected not in (actual, f"sha256:{actual}"):
            freshness = "stale"
    return {c["id"]: c for c in data["criteria"]}, freshness, raw


def _row(root, criterion, claim, freshness, files):
    located, problem = None, None
    source = str(claim.get("source") or "")
    quote = str(claim.get("quote") or "")
    if source:
        if source not in files or "sha256" not in files[source]:
            raise AuditInputError("source не входит в опись: нужны буквальные пути без alias/range")
        path = _relative(root, source)
        raw = _read(path)
        if _digest(raw) != files[source]["sha256"]:
            raise AuditInputError("source изменился после описи")
        body, q = acceptance_verify._norm(raw.decode("utf-8")), acceptance_verify._norm(quote)
        if len(q) < 4:
            problem = "цитата короче 4 символов"
        elif claim.get("evidence", "present") == "absent":
            problem = "отсутствие не подтверждается поиском цитаты"
        elif q in body:
            located = "file"
        else:
            problem = "цитата не найдена в указанном файле"
    found = located == "file" and freshness != "stale"
    return {"id": criterion["id"], "text": criterion["text"],
            "implementation": {"status": "located_quote" if found else "unknown",
                               "source": source or None, "quote": quote or None,
                               "grounding": located, "reason": problem},
            "verification": {"status": "stale" if freshness == "stale" else "not_checked",
                             "reason": "форма/цитата не доказывают поведение; команды не запускались"},
            "acceptance": {"status": "unknown", "reason": "независимый принимающий не установлен"},
            "supplied_claim": claim.get("status"),
            "next_action": "проверить поведение по этому критерию и получить независимую приёмку"}


def audit(root, requirements, base, head, evidence=None):
    """Читает ровно предоставленные документы; импортированный verdict всегда untrusted."""
    root = Path(root).resolve()
    if any(not re.fullmatch(r"[0-9a-f]{40}", s) for s in (base, head)):
        raise AuditInputError("base/head должны быть полными commit SHA")
    top = Path(_git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    if root != top:
        raise AuditInputError("корень должен быть корнем Git-проекта")
    for revision in (base, head):
        _git(root, "cat-file", "-e", revision + "^{commit}")
    before, fingerprint = _snapshot(root)
    if before["head"] != head:
        raise AuditInputError("head не совпадает с текущим HEAD проекта")
    criteria, requirement_bytes = _criteria(requirements)
    claims, freshness, evidence_bytes = _evidence(root, evidence, [c["id"] for c in criteria], before)
    changes = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                   "--name-status", "-z", base, head, "--").decode("utf-8").split("\0")
    rows = [_row(root, c, claims.get(c["id"], {}), freshness, before["files"]) for c in criteria]
    after, final_fingerprint = _snapshot(root)
    if before != after or fingerprint != final_fingerprint:
        raise AuditInputError("проект изменился во время анализа — отчёт недостоверен")
    if _read(requirements) != requirement_bytes or (evidence and _read(evidence) != evidence_bytes):
        raise AuditInputError("предоставленные документы изменились во время анализа")
    return {"schema_version": 1, "kind": "external-result-audit", "stability": "experimental",
            "base": base, "head": head, "input_fingerprint": fingerprint,
            "requirements_sha256": _digest(requirement_bytes),
            "changes": [{"status": s, "path": p} for s, p in zip(changes[::2], changes[1::2])],
            "dirty": before["raw_index_differs"], "dirty_comparison": "raw-bytes-and-index",
            "criteria": rows,
            "evidence": {"provenance": "supplied-untrusted" if evidence else "absent",
                         "freshness_hint": freshness,
                         "sha256": _digest(evidence_bytes) if evidence_bytes is not None else None},
            "coverage": "criteria_listed" if criteria else "requirements_absent",
            "ready": False, "executed_project_commands": False,
            "summary": f"Критериев: {len(rows)}; поведение не проверено, независимая приёмка не выполнена"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = audit(args.root, args.requirements, args.base, args.head, args.evidence)
    except (OSError, UnicodeError, ValueError, RecursionError, yaml.YAMLError) as exc:
        print(json.dumps({"kind": "external-result-audit", "ready": False, "error": str(exc)},
                         ensure_ascii=False))
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(report["summary"])
        for row in report["criteria"]:
            basis = "цитата найдена" if row["implementation"]["status"] == "located_quote" else "основание не установлено"
            behavior = "подтверждение устарело" if row["verification"]["status"] == "stale" else "поведение не проверено"
            print(f"{row['id']}: {row['text']}\n  {basis}; {behavior}; приёмка не подтверждена")
    return 1  # анализ выполнен, но независимая приёмка и поведение не подтверждены


if __name__ == "__main__":
    sys.exit(main())

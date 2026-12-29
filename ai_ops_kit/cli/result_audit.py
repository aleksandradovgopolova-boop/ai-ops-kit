"""Read-only внешний отчёт: цитата/свежесть не превращаются в приёмку (#1404).

Экспериментальный подинтент installer `audit result`. Не запускает код проекта,
не вызывает reviewer и не пишет отчёт в проверяемое дерево. Явные выбранные ID
и --apply отдельно разрешают перенос работы через существующий candidate_intake.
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
import unicodedata
from datetime import datetime
from pathlib import Path, PureWindowsPath

import yaml

from ai_ops_kit.checks import acceptance_result, phantom_completion
from ai_ops_kit.cli import result_intake
from ai_ops_kit.engine import acceptance_verify, reviewer_handoff
from ai_ops_kit.shared import claim_provenance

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
        if "completed" in item and type(item["completed"]) is not bool:
            raise AuditInputError("completed должен быть boolean, а не статусом приёмки")
        criteria.append({"id": cid, "text": text.strip(),
                         **({"completion_claimed": item["completed"]} if "completed" in item else {})})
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
        criteria = acceptance_verify.parse_criteria(text, include_completion_claims=True)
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


def _row(root, criterion, claim, freshness, files, change_contexts=None):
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
        elif str(claim.get("evidence") or "present").strip().lower() == "absent":
            located, problem = acceptance_verify._ground_quote(quote, (change_contexts or {}).get(source, ""), root, source,
                "absent", source_body=raw.decode("utf-8"))
        elif q in body:
            located = "file"
        else:
            problem = "цитата не найдена в указанном файле"
    found = located in ("file", "absence-proof") and freshness != "stale"
    return {"id": criterion["id"], "text": criterion["text"],
            "completion_claim": {"declared": criterion.get("completion_claimed"), "status": "unverified"},
            "implementation": {"status": ("located_absence" if located == "absence-proof" else "located_quote") if found else "unknown",
                               "source": source or None, "quote": quote or None,
                               "grounding": located, "reason": problem},
            "verification": {"status": "stale" if freshness == "stale" else "not_checked",
                             "reason": "форма/цитата не доказывают поведение; команды не запускались"},
            "acceptance": {"status": "unknown", "reason": "независимый принимающий не установлен"},
            "supplied_claim": claim.get("status"),
            "next_action": "проверить поведение по этому критерию и получить независимую приёмку"}


def _review_text(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise AuditInputError(name + ": нужна непустая строка до 4096 символов")
    return value


def _review_time(value):
    stamp = datetime.fromisoformat(_review_text(value, "время review/прогона"))
    if stamp.tzinfo is None:
        raise AuditInputError("время review/прогона требует часовой пояс")
    return stamp


def _review_json(raw):
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise AuditInputError("повторное JSON-поле в удостоверяемом документе: " + key)
            result[key] = value
        return result
    value = json.loads(raw, object_pairs_hook=unique_fields)
    _bounded_node(value)
    if not isinstance(value, dict):
        raise AuditInputError("документ проверки должен быть JSON-объектом")
    return value


class _AttestedReview:
    """Оператор удостоверяет происхождение; consumer проверяет bytes и применимость."""

    def __init__(self, root, files, evidence, raw, verification, operator_sha, writer, expected):
        if not isinstance(operator_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", operator_sha):
            raise AuditInputError("нужен SHA256 review из доверенного операторского канала")
        if _digest(raw) != operator_sha:
            raise AuditInputError("bytes review не совпадают с операторским SHA256")
        self.root, self.files, self.cache = root, files, {}
        self.total = len(raw)
        if Path(evidence).resolve().is_relative_to(root):
            raise AuditInputError("удостоверенное review должно находиться вне проекта")
        self.review = _review_json(raw)
        if type(self.review.get("schema_version")) is not int or self.review["schema_version"] != 1:
            raise AuditInputError("удостоверенное acceptance-result требует schema_version=1")
        self.reviewer = _review_text(self.review.get("reviewer"), "reviewer")
        normalize = lambda text: unicodedata.normalize("NFKC", text).strip().casefold()
        who, author = normalize(self.reviewer), normalize(_review_text(writer, "writer-session"))
        if who == author or who in reviewer_handoff._WRITER_IDENTITIES:
            raise AuditInputError("writer не может быть независимым принимающим")
        scope = self.review.get("external_audit")
        if not isinstance(scope, dict):
            raise AuditInputError("нет привязки external_audit")
        if normalize(_review_text(scope.get("writer_session"), "writer_session")) != author:
            raise AuditInputError("writer_session не совпадает с удостоверенным оператором writer")
        for name in expected:
            _review_text(scope.get(name), "external_audit." + name)
        self.stale = [name for name, value in expected.items() if scope[name] != value]
        self.reviewed_at = _review_time(self.review.get("reviewed_at"))
        self.directory = Path(verification).resolve().parent
        self.collection = self._document(verification)
        if self.cache[Path(verification)]["sha256"] != scope.get("verification_sha256"):
            raise AuditInputError("collection не совпадает с hash из удостоверенного review")
        if (type(self.collection.get("schema_version")) is not int or self.collection["schema_version"] != 1
                or self.collection.get("kind") != "evidence-collection"):
            raise AuditInputError("требуется существующий evidence-collection версии 1")
        if self.collection.get("revision") != expected["head"] or self.review.get("tested_revision") != expected["head"]:
            self.stale.append("tested_revision")
        self.current_tree = self._collector_tree()

    def _collector_tree(self):
        files = total = 0
        def bounded_hash(path):
            nonlocal files, total
            if path.resolve() != path:
                raise AuditInputError("перенаправление во входах collector")
            raw = _read(path)
            files += 1
            total += len(raw)
            if files > MAX_FILES or total > MAX_TOTAL_BYTES:
                raise AuditInputError("полный срез collector превышает предел чтения")
            return _digest(raw)
        try:
            return claim_provenance.tree_digest(self.root, file_hasher=bounded_hash, max_entries=MAX_FILES * 2)
        except (OSError, ValueError) as exc:
            raise AuditInputError("полный срез входов collector не подтверждён: " + str(exc)) from exc

    def _read_artifact(self, path):
        path = Path(path)
        if path not in self.cache:
            canonical = path.resolve()
            if canonical.is_relative_to(self.root):
                raise AuditInputError("удостоверяемые артефакты должны находиться вне проекта")
            raw = _read(path)
            self.total += len(raw)
            if self.total > MAX_TOTAL_BYTES:
                raise AuditInputError("пакет review превышает общий предел чтения")
            self.cache[path] = {"sha256": _digest(raw), "raw": raw, "canonical": canonical}
        return self.cache[path]["raw"]

    def _document(self, path):
        return _review_json(self._read_artifact(path))

    def _run(self, behavior):
        checks = self.collection.get("checks")
        if not isinstance(checks, dict) or not isinstance(checks.get("test"), dict):
            raise AuditInputError("collection не содержит test checks")
        if checks["test"].get("status") not in ("pass", "fail"):
            return None
        index, runs = behavior.get("run"), checks["test"].get("runs")
        if (behavior.get("check") != "test" or type(index) is not int or index < 0
                or not isinstance(runs, list) or index >= len(runs) or not isinstance(runs[index], dict)):
            raise AuditInputError("behavior требует точный test/run существующего collection")
        run = runs[index]
        if run.get("command") != _review_text(behavior.get("command"), "behavior.command"):
            raise AuditInputError("команда сценария не совпадает с фактически записанной")
        return run

    def _receipt(self, behavior, run):
        record = run.get("receipt")
        if not isinstance(record, dict) or type(record.get("schema_version")) is not int or record["schema_version"] != 1:
            return None
        inputs = record.get("inputs")
        if (not isinstance(inputs, dict) or any(not isinstance(inputs.get(key), str)
                or not re.fullmatch(r"[0-9a-f]{64}", inputs[key])
                for key in ("tree", "git", "command", "context", "extra")) or inputs.get("scope") != "local"):
            return None
        context = behavior.get("context")
        if (not isinstance(context, dict) or context.get("complete") is not True
                or any(not isinstance(context.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", context[key])
                       for key in ("toolchain", "dependencies", "environment"))):
            return None
        if (inputs["tree"] != behavior.get("collector_tree")
                or inputs["context"] != claim_provenance.digest(context)
                or inputs["command"] != claim_provenance.digest(run["command"])):
            raise AuditInputError("дерево/context/command сценария не совпадают с receipt")
        status, code = record.get("status"), run.get("exit_code")
        if (status not in ("PASS", "FAIL") or type(code) is not int or code in (5, 126, 127)
                or type(record.get("exit_code")) is not int or record["exit_code"] != code or run.get("denied")
                or run.get("ok") is not (code == 0) or (status == "PASS") != (code == 0)):
            return None
        if (record.get("reused") is not False or record.get("reuse_eligible") is not True
                or record.get("input_stability") != "stable"):
            return None
        observation = record.get("input_observation") or {}
        if (not isinstance(observation, dict) or observation.get("before") != inputs or observation.get("after") != inputs
                or observation.get("changed_paths") != [] or observation.get("changed_components") != []):
            return None
        expected = claim_provenance.digest({"inputs": inputs, "status": status, "exit_code": code})
        if record.get("evidence_digest") != expected or (code == 0 and not claim_provenance.reusable(record, inputs)):
            return None
        if _review_time(record.get("completed_at")) > self.reviewed_at:
            raise AuditInputError("review предшествует проверяемому прогону")
        return record

    def _log(self, behavior):
        log = behavior.get("log")
        if not isinstance(log, dict) or log.get("complete") is not True:
            return None
        name = _review_text(log.get("path"), "log.path")
        if "/" in name or "\\" in name:
            raise AuditInputError("лог должен быть соседним файлом collection")
        path = _relative(self.directory, name)
        raw = self._read_artifact(path)
        if _digest(raw) != log.get("sha256"):
            raise AuditInputError("hash сценарного лога не совпадает с review")
        quote = _review_text(log.get("quote"), "log.quote")
        if len(quote.strip()) < 4 or acceptance_verify._norm(quote) not in acceptance_verify._norm(raw.decode("utf-8")):
            raise AuditInputError("наблюдение не найдено в сценарном логе")
        return {"path": name, "sha256": _digest(raw), "quote": quote}

    def apply(self, row, claim):
        if self.stale:
            row["verification"] = {"status": "stale", "reason": "изменились входы: " + ", ".join(self.stale)}
            row["acceptance"] = {"status": "stale", "reviewer": self.reviewer}
            row["next_action"] = "обновить прогон и независимое заключение для текущих входов"
            return
        behavior = claim.get("behavior")
        result = self._behavior(row, behavior) if isinstance(behavior, dict) else None
        if result:
            row["verification"] = result
        if row["verification"]["status"] == "stale":
            row["acceptance"] = {"status": "stale", "reviewer": self.reviewer}
            row["next_action"] = "обновить прогон и независимое заключение для текущих входов"
            return
        status = ("accepted" if claim["status"] == "met" and row["verification"]["status"] == "confirmed"
                  and row["implementation"]["status"] in ("located_quote", "located_absence")
                  else "not_accepted" if claim["status"] == "unmet" or row["verification"]["status"] == "failed"
                  else "needs_decision")
        row["acceptance"] = {"status": status, "reviewer": self.reviewer,
                             "provenance": "operator_attested", "reason": claim.get("reason")}
        if status == "accepted":
            row["next_action"] = "проверить остальные условия поставки проекта"
        elif row["verification"]["status"] == "failed":
            row["next_action"] = "исправить сценарий, повторить проверку и независимую приёмку"
        else:
            row["next_action"] = "получить недостающий поведенческий прогон или решение независимого принимающего"
        if "follow_up" in claim:
            if claim["follow_up"] != "verification":
                raise AuditInputError("follow_up поддерживает только явный запрос verification")
            if (claim["status"] == "undetermined" and "behavior" not in claim
                    and row["verification"]["status"] == "not_checked"):
                tree = self.review["external_audit"].get("collector_tree")
                if not isinstance(tree, str) or not re.fullmatch(r"[0-9a-f]{64}", tree):
                    row["next_action"] = "удостоверить полный срез проекта для запроса проверки"
                    return
                if tree != self.current_tree:
                    row["verification"] = {"status": "stale", "reason": "изменился полный срез запроса проверки"}
                    row["acceptance"] = {"status": "stale", "reviewer": self.reviewer}
                    row["next_action"] = "обновить независимый запрос проверки для текущих входов"
                    return
                row["verification"].update(follow_up="verification",
                    follow_up_reason=_review_text(claim.get("reason"), "основание запроса проверки"))
                row["next_action"] = "найти или добавить релевантный сценарий и получить его наблюдение"
        result_intake.assess_gap(row, claim, self.files, self.current_tree, self.review["external_audit"])

    def _behavior(self, row, behavior):
        relevance = behavior.get("relevance")
        reason = _review_text(behavior.get("reason"), "обоснование релевантности")
        if relevance not in ("covers", "partial", "unrelated"):
            raise AuditInputError("неизвестная оценка релевантности сценария")
        if relevance == "unrelated":
            return {"status": "not_checked", "reason": reason}
        run = self._run(behavior)
        if run is None:
            return {"status": "not_checked", "reason": "collection не подтверждает исполнение test"}
        record = self._receipt(behavior, run)
        if record is None:
            return {"status": "not_checked", "reason": "нет полного исходного наблюдения PASS/FAIL и контекста"}
        if record["inputs"]["tree"] != self.current_tree:
            return {"status": "stale", "reason": "изменился полный срез входов collector, включая ignored inputs"}
        source = _review_text(behavior.get("source"), "behavior.source")
        quote = _review_text(behavior.get("quote"), "behavior.quote")
        grounded = _row(self.root, row, {"source": source, "quote": quote}, "same_revision", self.files)
        log = self._log(behavior)
        if grounded["implementation"]["status"] != "located_quote" or log is None:
            return {"status": "not_checked", "reason": "нет заземлённого сценария и полного лога"}
        status = "failed" if run["exit_code"] else "partial" if relevance == "partial" else "confirmed"
        return {"status": status, "reason": reason, "relevance": relevance,
                "scenario": _review_text(behavior.get("scenario"), "scenario"),
                "source": source, "quote": quote, "command": run["command"], "exit_code": run["exit_code"],
                "observed_at": record["completed_at"], "context": behavior["context"],
                "context_scope": "recorded_environment_only", "log": log,
                "provenance": "operator_attested_review_and_collection"}

    def verify_unchanged(self):
        for path, record in self.cache.items():
            if path.resolve() != record["canonical"] or _digest(_read(path)) != record["sha256"]:
                raise AuditInputError("предоставленный артефакт изменился во время анализа")
        if self._collector_tree() != self.current_tree:
            raise AuditInputError("полный срез входов collector изменился во время анализа")


def _summary(rows):
    axes = {axis: {} for axis in ("implementation", "verification", "acceptance")}
    for row in rows:
        for axis, counts in axes.items():
            status = row[axis]["status"]
            counts[status] = counts.get(status, 0) + 1
    verified, accepted = axes["verification"].get("confirmed", 0), axes["acceptance"].get("accepted", 0)
    if not rows:
        text = "Критерии не предоставлены: полнота не оценена; поведение и приёмка не подтверждены"
    else:
        text = (f"Из {len(rows)} критериев: поведение подтверждено по {verified}, "
                f"частично по {axes['verification'].get('partial', 0)}, "
                f"не проверено по {axes['verification'].get('not_checked', 0)}, "
                f"не прошло проверку по {axes['verification'].get('failed', 0)}, "
                f"устарело по {axes['verification'].get('stale', 0)}; "
                f"независимым принимающим принято {accepted} из {len(rows)}")
    return {"total": len(rows), **axes}, text


def audit(root, requirements, base, head, evidence=None, *, verification=None,
          operator_review_sha256=None, writer_session=None):
    """Анализ не исполняет проект; внешнее удостоверение происхождения задаёт оператор."""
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
    absence_sources = sorted({str(c["source"]) for c in claims.values()
                              if str(c.get("evidence") or "present").strip().lower() == "absent"})
    change_contexts = {source: _git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", base, head,
                                    "--", ":(literal)" + source).decode("utf-8") for source in absence_sources}
    rows = [_row(root, c, claims.get(c["id"], {}), freshness, before["files"], change_contexts) for c in criteria]
    review = None
    trust_args = (verification, operator_review_sha256, writer_session)
    if any(value is not None for value in trust_args):
        if evidence is None or any(value is None for value in trust_args):
            raise AuditInputError("удостоверенный режим требует evidence, verification, operator-review-sha256 и writer-session")
        review = _AttestedReview(root, before["files"], evidence, evidence_bytes, verification,
            operator_review_sha256, writer_session,
            {"root": str(root), "base": base, "head": head, "requirements_sha256": _digest(requirement_bytes),
             "input_fingerprint": fingerprint})
        if freshness == "stale":
            review.stale.append("supplied_artifacts")
        for row in rows:
            review.apply(row, claims[row["id"]])
    after, final_fingerprint = _snapshot(root)
    if before != after or fingerprint != final_fingerprint:
        raise AuditInputError("проект изменился во время анализа — отчёт недостоверен")
    if _read(requirements) != requirement_bytes or (evidence and _read(evidence) != evidence_bytes):
        raise AuditInputError("предоставленные документы изменились во время анализа")
    if review:
        review.verify_unchanged()
    binding = ("stale" if review and (review.stale or any(
        row["verification"]["status"] == "stale" for row in rows)) else "matched" if review else "untrusted")
    requirements_hash = _digest(requirement_bytes)
    scope = claim_provenance.digest([str(root), requirements_hash])
    candidates = (result_intake.preview(rows, scope, requirements_hash, head, fingerprint, operator_review_sha256)
                  if binding == "matched" else [])
    completion = phantom_completion.reviewed_claims(rows)
    counts, summary = _summary(rows)
    if completion["checked"]:
        summary += (f"; отметок о завершении: {completion['checked']}, "
                    f"противоречат наблюдению: {len(completion['contradicted'])}, "
                    f"не подтверждены: {len(completion['unverified'])}")
    return {"schema_version": 1, "kind": "external-result-audit", "stability": "experimental",
            "base": base, "head": head, "input_fingerprint": fingerprint,
            "requirements_sha256": requirements_hash, "local_scope_sha256": scope,
            "changes": [{"status": s, "path": p} for s, p in zip(changes[::2], changes[1::2])],
            "dirty": before["raw_index_differs"], "dirty_comparison": "raw-bytes-and-index",
            "criteria": rows,
            "completion_claims": completion,
            "evidence": {"provenance": "operator-attested" if review else "supplied-untrusted" if evidence else "absent",
                         "freshness_hint": freshness,
                         "binding_status": binding,
                         "identity_authority": "external_operator" if review else None,
                         "identity_automatically_verified": False,
                         "reviewed_at": review.reviewed_at.isoformat() if review else None,
                         "verification_sha256": review.review["external_audit"]["verification_sha256"] if review else None,
                         "sha256": _digest(evidence_bytes) if evidence_bytes is not None else None},
            "candidate_preview": candidates,
            "candidate_preview_note": "Только предложения; план и очередь задач не изменяются, импорт отчёта не предусмотрен.",
            "coverage": "criteria_listed" if criteria else "requirements_absent",
            "counts": counts,
            "criteria_verified": bool(rows) and all(row["verification"]["status"] == "confirmed" for row in rows),
            "criteria_accepted": bool(rows) and all(row["acceptance"]["status"] == "accepted" for row in rows),
            "ready": False, "executed_project_commands": False,
            "readiness_reason": "Готовность к поставке не оценена: отчёт не проверяет все обязательные проверки проекта",
            "summary": summary}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--verification", type=Path)
    parser.add_argument("--operator-review-sha256", help="оператор удостоверил происхождение review и получил SHA из доверенного канала")
    parser.add_argument("--writer-session", help="identity автора из внешнего операторского контекста")
    parser.add_argument("--accept-candidate", action="append", help="явно выбрать ID предложения для существующего плана; повторяем")
    parser.add_argument("--goal", help="направление выбранной работы в плане")
    parser.add_argument("--apply", action="store_true", help="записать только явно выбранные предложения; иначе dry-run")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if (args.apply or args.goal) and not args.accept_candidate:
        parser.error("--apply/--goal требуют явного --accept-candidate ID")
    try:
        def current_audit():
            return audit(args.root, args.requirements, args.base, args.head, args.evidence,
                         verification=args.verification, operator_review_sha256=args.operator_review_sha256,
                         writer_session=args.writer_session)
        report = current_audit()
        if args.accept_candidate:
            report["candidate_intake"] = result_intake.accept(
                args.root, args.accept_candidate, report, refresh=current_audit, read_bytes=_read,
                goal=args.goal, apply=args.apply)
            if report["candidate_intake"]["applied"]:
                report["candidate_preview_note"] = "Аудит описывает срез до записи плана; работа добавлена по явному решению, результат не принят."
    except (OSError, UnicodeError, ValueError, RecursionError, yaml.YAMLError) as exc:
        print(json.dumps({"kind": "external-result-audit", "ready": False, "error": str(exc)},
                         ensure_ascii=False))
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(report["summary"] + "\n" + report["readiness_reason"])
        if report["completion_claims"]["verdict"] == "phantom":
            print("Ложные отметки выполнения: " + ", ".join(report["completion_claims"]["contradicted"]))
        for row in report["criteria"]:
            basis = {"located_quote": "цитата найдена", "located_absence": "удаление фрагмента из полного файла подтверждено"}.get(
                row["implementation"]["status"], "основание не установлено")
            behavior = {"confirmed": "поведение проверено в указанной среде", "partial": "поведение проверено частично",
                        "failed": "проверка поведения не пройдена", "stale": "подтверждение устарело"}.get(
                            row["verification"]["status"], "поведение не проверено")
            acceptance = "принято независимым принимающим" if row["acceptance"]["status"] == "accepted" else "приёмка не подтверждена"
            print(f"{row['id']}: {row['text']}\n  {basis}; {behavior}; {acceptance}\n  Далее: {row['next_action']}")
            if row["completion_claim"]["declared"] is True:
                label = {"supported": "подтверждена", "contradicted": "противоречит наблюдению", "unverified": "не подтверждена"}
                print("  Отметка о завершении: " + label[row["completion_claim"]["status"]])
            if row.get("semantic_gap", {}).get("status") == "reported":
                print("  Независимый разбор прочитанного среза: " + row["semantic_gap"]["reason"])
        print(report["candidate_preview_note"])
        for candidate in report["candidate_preview"]:
            print(f"  {candidate['id']}: {candidate['title']}: {candidate['rationale']}")
        if "candidate_intake" in report:
            print("План обновлён." if report["candidate_intake"]["applied"] else "План не изменён.")
            print(json.dumps(report["candidate_intake"], ensure_ascii=False))
    return 1  # анализ выполнен, но независимая приёмка и поведение не подтверждены


if __name__ == "__main__":
    sys.exit(main())

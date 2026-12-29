"""Сторож фантомных отметок о выполнении (#1404, срез 1).

КЛАСС ДЕФЕКТА. Пункт плана задачи или критерий приёмки отмечен `[x]`, а реализации или теста за ним
нет. Отметку читают как «сделано»: следующая сессия, ревьюер и владелец верят чекбоксу, потому что
проверить его нечем. Гейты при этом говорят PASS/FAIL про то, что запущено, а не про то, что
объявлено выполненным.

ЧТО СЧИТАЕТСЯ ДОКАЗАТЕЛЬСТВОМ (решено по коду кита, а не придумано). Ссылка в тексте отмеченного
пункта (с его строками-продолжениями) на СУЩЕСТВУЮЩИЙ файл реализации или теста: `путь` в обратных
кавычках или голый путь с «/» и расширением, `путь:12`/`путь:12-20`, цель markdown-ссылки `[т](путь)`,
каталог кода/тестов `src/`; для теста — `путь::имя`. `путь::имя` — СЛАБАЯ привязка: проверяется лишь,
что имя встречается в файле, а не что там определён такой тест. Документация (`.md`/`.rst`/…,
`docs/`, LICENSE) доказательством НЕ является — иначе «готово» закрывалось бы ссылкой на уже
существующий README (ложный clean). Классификация путей — та же, что у `regression_evidence`
(`is_doc_path` / `is_test_path`: тест важнее документа, конфиги считаются кодом). Блоки кода
(```/~~~) пунктами не считаются. Опора — два прецедента: `evidence`/`finding` в плане обязаны
резолвиться от корня (`planning.delivery_plan`), а цитата судьи заземляется в названном файле
(`engine.acceptance_verify`). Ссылка на несуществующий файл хуже её отсутствия — она краснеет так
же, как отсутствие ссылки.

ЧЕСТНАЯ ГРАНИЦА. Эвристики по глаголам («удалить `src/old.py`») нет: ссылка на удалённый файл
краснеет, а причина подсказывает пометить намеренное удаление «без кода: удалён». Ссылка доказывает, что отметка ПРИВЯЗАНА к реальному коду или тесту, а не что
критерий ВЫПОЛНЕН по смыслу: смысловую сверку делает `acceptance_verify` (независимый судья), и
сторож её не подменяет. Что названный тест проходит, сторож тоже не утверждает.

ИСКЛЮЧЕНИЕ для пунктов без кода (согласование, решение): «без кода: <причина>» или «no-code:
<причина>». Пункт проходит предупреждением с причиной; пустая причина исходом не является.

ВЕРДИКТЫ — четыре, и они не сливаются:
  clean          — источники прочитаны, каждая отметка привязана (или честно освобождена);
  phantom        — есть отметка без доказательства; называются пункт, место и причина;
  unverified     — источник не прочитан (битый YAML, не UTF-8, неизвестная форма раздела) —
                   это НЕ «чисто»: молчание о непрочитанном и есть ложный зелёный;
  not_applicable — проверять нечего: ни плана задачи, ни критериев приёмки в репозитории нет.

Слой primitives: stdlib + pyyaml, только чтение. Вход процессом — `validation/validate_phantom_completion`.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

_ITEM = re.compile(r"^(?P<indent>\s*)(?:[-*+]|\d+[.)])\s+\[(?P<mark>[ xX])\]\s*(?P<body>.*)$")
_BACKTICK = re.compile(r"`([^`\s]+)`")
# Цель markdown-ссылки `[текст](src/a.py)` — тоже ссылка на файл.
_MD_LINK = re.compile(r"\]\(([^)\s]+)\)")
# `путь:12` и `путь:12-20` — ссылка на строки файла; суффикс снимается, проверяется сам файл.
_REF = re.compile(r"^(?P<path>[\w./-]+\.(?P<ext>[A-Za-z][A-Za-z0-9]{0,9}))(?::\d+(?:-\d+)?)?"
                  r"(?:::(?P<name>[A-Za-z_][\w.\[\]:-]*))?$")
# Каталог (`src/`) — ссылка, если оканчивается «/»: «реализация в каталоге» тоже называет место.
_DIR_REF = re.compile(r"^(?P<path>[\w.-][\w./-]*/)$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_ITEM_MARKER = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
# Статусы раздела, не заполненного НАМЕРЕННО (словарь spec_levels.SECTION_STATUSES): критериев нет
# честно, а не «не прочитали». `needs_human` — долг, но отметок `[x]` в нём ещё нет.
_NOT_PROVIDED = {"missing", "declined", "not_applicable", "needs_human"}
_SECTION_META_KEYS = {"status", "note"}
_EXEMPT = re.compile(r"(?:без кода|no-code)\s*:\s*(?P<reason>[^)\n]*)", re.IGNORECASE)
_TRIM = ",.;:!?()[]{}«»\"'"
# Путь без «/» засчитывается ссылкой только с узнаваемым расширением файла: иначе `config.timeout`
# в тексте критерия читался бы ссылкой на несуществующий файл и краснел ложно.
_SLASHLESS_EXT = {"py", "md", "yaml", "yml", "json", "toml", "js", "mjs", "ts", "tsx", "jsx", "sh",
                  "txt", "cfg", "ini", "go", "rs", "java", "kt", "swift", "rb", "css", "html", "sql"}
_SPEC_TEXT_KEYS = ("content", "text", "value")
# Документация ≠ реализация: зеркало gates/regression_evidence (checks не импортирует gates вверх).
_DOC_SUFFIXES = (".md", ".markdown", ".rst", ".txt", ".adoc")
_DOC_NAMES = ("LICENSE", "NOTICE", "CODEOWNERS")
_DOC_DIR_SEGMENTS = ("docs", "doc", "documentation")
_TEST_MARKERS = ("test_", "_test.", ".test.", ".spec.", "_spec.")
_TEST_DIRS = ("tests/", "test/", "__tests__/", "spec/")


class SourceError(Exception):
    """Источник нельзя прочитать честно: вердикт по нему — unverified, а не «отметок нет»."""


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _norm(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def is_test_path(path: str) -> bool:
    """Тест по соглашению имён/каталогов — как regression_evidence.is_test_path."""
    p = _norm(path)
    name = p.rstrip("/").rsplit("/", 1)[-1]
    if any(seg in p for seg in _TEST_DIRS):
        return True
    return name.startswith("test_") or any(m in name for m in _TEST_MARKERS)


def is_doc_path(path: str) -> bool:
    """Документация по суффиксу/имени/каталогу — как regression_evidence.is_doc_path + docs/."""
    p = _norm(path)
    name = p.rstrip("/").rsplit("/", 1)[-1]
    if name in _DOC_NAMES or any(name.endswith(x) for x in _DOC_SUFFIXES):
        return True
    segments = [s for s in p.rstrip("/").split("/") if s]
    return any(seg in _DOC_DIR_SEGMENTS for seg in segments)


def is_implementation_evidence(path: str) -> bool:
    """Доказательство выполнения — код или тест; документация не считается (тест важнее документа)."""
    if is_test_path(path):
        return True
    return not is_doc_path(path)


def _candidate(token: str, backticked: bool):
    token = token.strip(_TRIM) if not backticked else token
    d = _DIR_REF.match(token)
    if d:
        return d["path"], None
    m = _REF.match(token)
    if not m:
        return None
    if "/" not in m["path"] and (not backticked or m["ext"].lower() not in _SLASHLESS_EXT):
        return None
    return m["path"], m["name"]


def references(text: str) -> list:
    """Ссылки на файлы в тексте пункта -> [(путь, имя|None)] без повторов, в порядке появления."""
    found = []
    for tok in _BACKTICK.findall(text) + _MD_LINK.findall(text):
        found.append(_candidate(tok, backticked=True))
    for tok in _MD_LINK.sub(" ", _BACKTICK.sub(" ", text)).split():
        found.append(_candidate(tok, backticked=False))
    out = []
    for ref in found:
        if ref and ref not in out:
            out.append(ref)
    return out


def _resolve_problem(root: Path, path: str, name) -> str | None:
    """None — ссылка резолвится как реализация/тест; иначе причина продуктовым языком."""
    target = (root / path).resolve()
    if not target.is_relative_to(root.resolve()):
        return f"`{path}` указывает за пределы репозитория"
    if path.endswith("/"):
        if not target.is_dir():
            return f"названный каталог `{path}` не существует"
        if not is_implementation_evidence(path):
            return (f"названный каталог `{path}` — документация, а не реализация или тест "
                    f"(для пункта без кода — «без кода: <причина>»)")
        return None
    if not target.is_file():
        return f"названный файл `{path}` не существует"
    if not is_implementation_evidence(path):
        return (f"названный файл `{path}` — документация, а не реализация или тест "
                f"(для пункта без кода — «без кода: <причина>»)")
    if name:
        leaf = name.split("::")[-1].split("[")[0].split(".")[-1]
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return f"названный файл `{path}` не читается"
        if not re.search(rf"\b{re.escape(leaf)}\b", text):
            return f"в `{path}` нет `{leaf}`"
    return None


def checked_items(text: str) -> list:
    """Отмеченные пункты -> [{'line': N, 'text': текст с продолжениями}].

    Продолжение — непустая строка с отступом глубже маркера, не являющаяся чекбоксом: ссылка на
    реализацию часто стоит строкой ниже. Соседний пункт продолжением не бывает, поэтому ссылка из
    неотмеченного соседа отмеченному не засчитывается.
    """
    items, cur, fence = [], None, None
    for no, line in enumerate(text.splitlines(), start=1):
        f = _FENCE.match(line)
        if f and (fence is None or f.group(1) == fence):
            fence = None if fence else f.group(1)     # пример в блоке кода — не пункт
            cur = None
            continue
        if fence:
            continue
        m = _ITEM.match(line)
        if m:
            cur = None
            if m["mark"] in "xX":
                cur = {"line": no, "text": m["body"].strip(), "indent": len(m["indent"])}
                items.append(cur)
            continue
        indent = len(line) - len(line.lstrip())
        if cur is not None and line.strip() and indent > cur["indent"]:
            cur["text"] = f"{cur['text']} {line.strip()}"
        elif line.strip():
            cur = None
    return [{"line": i["line"], "text": i["text"]} for i in items]


def judge_item(root: Path, item: dict) -> dict:
    """Один отмеченный пункт -> {'status': proven|exempt|phantom, 'kind', 'reason'}.

    Доказательство — ссылки на существующий код/тест без битых путей. Битая ссылка портит пункт
    даже рядом с валидной (как в исходном стороже). Документация сама по себе не доказывает;
    если рядом есть код/тест и нет битых путей — документационный шум не портит.
    """
    refs = references(item["text"])
    ok, problems, non_impl = [], [], []
    for path, name in refs:
        problem = _resolve_problem(root, path, name)
        if problem is None:
            ok.append(path)
        elif "документация, а не реализация или тест" in problem:
            non_impl.append(problem)
        else:
            problems.append(problem)
    if problems:
        return {"status": "phantom", "kind": "dangling_reference",
                "reason": "отмечено выполненным, но " + "; ".join(problems)
                + " (если файл удалён намеренно — пометь пункт «без кода: удалён»)"}
    if ok:
        return {"status": "proven", "kind": None, "reason": None}
    if non_impl:
        return {"status": "phantom", "kind": "non_implementation_reference",
                "reason": "отмечено выполненным, но " + "; ".join(non_impl)}
    ex = _EXEMPT.search(item["text"])
    if ex:
        reason = ex["reason"].strip()
        if reason:
            return {"status": "exempt", "kind": None, "reason": reason}
        return {"status": "phantom", "kind": "empty_exemption",
                "reason": "отмечено выполненным «без кода», но причина не названа"}
    return {"status": "phantom", "kind": "no_reference",
            "reason": "отмечено выполненным, но не названо, где реализация или тест"}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise SourceError("файл не найден") from exc
    except UnicodeDecodeError as exc:
        raise SourceError("файл не в кодировке UTF-8") from exc
    except OSError as exc:
        raise SourceError(f"файл не читается ({exc.strerror or exc})") from exc


def _dict_section_text(node: dict) -> str:
    """{status, content|text|value} -> текст. Иная форма (`{criteria: […]}`, `{status: complete}`
    без текста) — НЕ «критериев нет», а непрочитанный источник: молчание было бы ложным зелёным."""
    status = node.get("status")
    for key in _SPEC_TEXT_KEYS:
        if key in node:
            val = node[key]
            if val is not None and not isinstance(val, str):
                raise SourceError(f"acceptance_criteria.{key}: неизвестная форма")
            if (val or "").strip() or status in _NOT_PROVIDED:
                return val or ""
            raise SourceError(f"acceptance_criteria: статус {status!r}, а текста нет")
    if status in _NOT_PROVIDED and set(node) <= _SECTION_META_KEYS:
        return ""
    raise SourceError("acceptance_criteria: неизвестная форма раздела "
                      f"(ключи {sorted(map(str, node))})")


def _section_text(node) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        if not all(isinstance(x, str) for x in node):
            raise SourceError("acceptance_criteria: пункт списка не строка")
        return "\n".join(x if _ITEM_MARKER.match(x) else f"- {x}" for x in node)
    if isinstance(node, dict):
        return _dict_section_text(node)
    raise SourceError("acceptance_criteria: неизвестная форма раздела")


def spec_acceptance_text(path: Path):
    """features/<wid>/spec.yaml -> текст раздела acceptance_criteria, или None — раздела нет."""
    try:
        doc = yaml.safe_load(_read_text(path))
    except yaml.YAMLError as exc:
        raise SourceError("YAML не разбирается") from exc
    if doc is None:
        return None
    if not isinstance(doc, dict):
        raise SourceError("spec.yaml не является картой")
    sections = doc.get("sections")
    if sections is None:
        return None
    if not isinstance(sections, dict):
        raise SourceError("sections не является картой")
    if "acceptance_criteria" not in sections:
        return None
    return _section_text(sections["acceptance_criteria"])


def discover(root: Path) -> list:
    """Известные места отметок -> [(путь, вид)]: план задачи OpenSpec и критерии приёмки спеки."""
    found = []
    changes = root / "openspec" / "changes"
    if changes.is_dir():
        found += [(p, "markdown") for p in sorted(changes.glob("*/tasks.md"))
                  if p.parent.name != "archive"]
    features = root / "features"
    if features.is_dir():
        found += [(p, "spec") for p in sorted(features.glob("*/spec.yaml"))]
    return found


def _empty_report() -> dict:
    return {"verdict": None, "sources": [], "checked": 0,
            "findings": [], "warnings": [], "unreadable": []}


def _scan_source(root: Path, path: Path, kind: str, rep: dict) -> None:
    rel = _rel(path, root)
    try:
        text = _read_text(path) if kind == "markdown" else spec_acceptance_text(path)
    except SourceError as exc:
        rep["unreadable"].append({"source": rel, "reason": str(exc)})
        return
    if text is None:
        return
    rep["sources"].append(rel)
    for item in checked_items(text):
        rep["checked"] += 1
        verdict = judge_item(root, item)
        entry = {"source": rel, "line": item["line"], "item": item["text"]}
        if verdict["status"] == "phantom":
            rep["findings"].append({**entry, "kind": verdict["kind"], "reason": verdict["reason"]})
        elif verdict["status"] == "exempt":
            rep["warnings"].append({**entry, "reason": verdict["reason"]})


def _verdict(rep: dict) -> str:
    if rep["findings"]:
        return "phantom"
    if rep["unreadable"]:
        return "unverified"
    if not rep["sources"]:
        return "not_applicable"
    return "clean"


def scan(root, files=None) -> dict:
    """Проверить отметки репозитория. files — явные markdown-файлы (TaskBrief и т.п.) поверх
    известных мест. Только читает. -> отчёт с вердиктом clean|phantom|unverified|not_applicable."""
    root = Path(root)
    rep = _empty_report()
    sources = discover(root) + [(Path(f), "markdown") for f in (files or [])]
    for path, kind in sources:
        _scan_source(root, path, kind, rep)
    rep["verdict"] = _verdict(rep)
    return rep


_HEADLINE = {
    "clean": "Фантомных отметок нет: каждая отметка о выполнении привязана к коду или тесту.",
    "phantom": "Есть отметки о выполнении без реализации или теста — их нельзя читать как «сделано».",
    "unverified": "Проверка неполная: часть источников не прочитана, поэтому «чисто» сказать нельзя.",
    "not_applicable": "Проверять нечего: плана задачи и критериев приёмки с отметками в репозитории нет.",
}


def render(rep: dict) -> list:
    """Отчёт -> строки для человека: вывод, затем места и причины."""
    lines = [_HEADLINE[rep["verdict"]],
             f"Источников прочитано: {len(rep['sources'])}, отмеченных пунктов: {rep['checked']}."]
    for f in rep["findings"]:
        lines.append(f"  - {f['source']}:{f['line']} «{f['item']}» — {f['reason']}")
    for u in rep["unreadable"]:
        lines.append(f"  - {u['source']}: не прочитан — {u['reason']}")
    for w in rep["warnings"]:
        lines.append(f"  - {w['source']}:{w['line']} без кода — {w['reason']}")
    return lines


def reviewed_claims(rows):
    """Заявление о завершении отдельно от свежего наблюдения и независимой приёмки."""
    result = {"checked": 0, "supported": [], "contradicted": [], "unverified": [],
              "scope": "provided_criteria_only"}
    for row in rows:
        declaration = row["completion_claim"]
        if declaration["declared"] is not True:
            declaration["status"] = "not_claimed"
            continue
        result["checked"] += 1
        status = ("supported" if row["acceptance"]["status"] == "accepted"
                  else "contradicted" if row["verification"]["status"] == "failed"
                  and row["supplied_claim"] == "unmet"
                  and row["verification"].get("relevance") == "covers"
                  and row["acceptance"].get("provenance") == "operator_attested" else "unverified")
        declaration["status"] = status
        result[status].append(row["id"])
    result["verdict"] = ("phantom" if result["contradicted"] else "unverified" if result["unverified"]
                         else "clean" if result["checked"] else "not_applicable")
    return result

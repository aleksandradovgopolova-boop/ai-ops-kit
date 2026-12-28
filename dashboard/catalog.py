"""Read-only product catalog and roadmap for the shared console."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

try:
    import yaml
except ImportError:
    yaml = None

_YAML_ERROR = yaml.YAMLError if yaml else ValueError


_PHASES = ("Сейчас", "Следующий результат", "Дальше")
_STATES = {"live": "Доступны", "limited": "Ограничены",
           "not_started": "Не начаты", "forbidden": "Запрещены"}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _records(items):
    return (v for v in items if isinstance(v, dict)) if isinstance(items, list) else ()


def _read(root, rel):
    if not _text(rel) or Path(rel).is_absolute() or ".." in Path(rel).parts or "\\" in rel:
        return ""
    try:
        path = root / rel
        if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
            return ""
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError, RuntimeError):
        return ""


def _sections(markdown):
    body = re.sub(r"<!--.*?(?:-->|$)", "", markdown, flags=re.S)
    parts = re.split(r"^##[ \t]+([^\n]+)$", body, flags=re.M)
    return {k.strip(): v.strip() for k, v in zip(parts[1::2], parts[2::2])}


def _table(section):
    for line in section.splitlines():
        if line.startswith("| `"):
            cells = [v.strip().replace("`", "") for v in line.strip().strip("|").split("|")]
            if len(cells) >= 4 and cells[0]:
                yield cells


def _inventory(root):
    path = "docs/capability-map.md"
    sections = _sections(_read(root, path))
    rows = [["Команды", r[0], "", " · ".join(r[1:-2])]
            for r in _table(sections.get("Команды владельца", ""))]
    if not sections:
        return [], ""
    try:
        registry = yaml.safe_load(_read(root, "registry/agents.yaml")) if yaml else None
    except (_YAML_ERROR, ValueError, RecursionError):
        registry = None
    if isinstance(registry, dict):
        rows.extend(["Роли", a["id"], _text(a.get("domain")), _text(a.get("purpose"))]
                    for a in _records(registry.get("agents")) if _text(a.get("id")))
    for r in _table(sections.get("Quality gates", "")):
        status = "Обязательная" if "(enforced)" in r[2] else "Рекомендация" if "advisory" in r[2] else r[2]
        rows.append(["Проверки", r[0], status, " ".join(r[3:])])
    return rows, path


def _manifest(data):
    """Use only the fields already selected for export by child_sources."""
    rows = []
    modal = (data.get("modals") or {}).get("capability") or {}
    for group in _records(modal.get("sections")):
        for item in _records(group.get("list")):
            description, _, status = _text(item.get("desc")).rpartition(" · статус в описи: ")
            if _text(item.get("name")):
                rows.append([_text(group.get("h")), item["name"], status, description])
    return rows


def _product(root, data, spine):
    item = spine.get("capability", {})
    path = _text(item.get("path"))
    if item.get("state") == "catalog":
        return _manifest(data), path, {}
    caps = data.get("product_capabilities")
    if not isinstance(caps, dict):
        return [], "", {}
    path = _text(caps.get("path"))
    if not _read(root, path):
        return [], "", {}
    rows = []
    for group in _records(caps.get("sections")):
        for entry in _records(group.get("rows")):
            state = _STATES.get(_text(entry.get("state")))
            name = _text(entry.get("name"))
            if name and state:
                rows.append([state, name, _text(group.get("title")), _text(entry.get("proof"))])
    return rows, path, {"Доступны": "доступны", "Ограничены": "ограничены",
                        "Не начаты": "не реализованы", "Запрещены": "запрещены"}


def _clean(value):
    value = re.sub(r"^`[^`]+`\s*[—-]\s*", "", value)
    value = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", value)
    return " ".join(value.replace("**", "").replace("`", "").split())


def _short(value):
    return value if len(value) <= 66 else value[:65].rsplit(" ", 1)[0] + "…"


def _roadmap(root, data, spine):
    path = spine.get("roadmap", {}).get("path", "ROADMAP.md")
    sections = _sections(_read(root, path))
    fallback = {h.get("key"): h.get("items") for h in _records(data.get("roadmap"))
                if isinstance(h.get("key"), str) and isinstance(h.get("items"), list)}
    rows, stages = [], []
    for heading, key in [("Сейчас", "now"), ("Следующий результат", ""), ("Дальше", "next"),
                         ("Later", "later"), ("На паузе", ""), ("Достигнуто", ""),
                         ("Что принято в основной ветке", "")]:
        label = {"Later": "Отложено", "Что принято в основной ветке": "В основной ветке"}.get(heading, heading)
        block = sections.get(heading, "")
        items = [v.split("\n\n")[0] for v in re.split(r"(?m)^- ", block)[1:]]
        if not items and heading == "Следующий результат" and block:
            items = [block.split("\n\n")[-1]]
        start = len(rows)
        for raw in items or fallback.get(key, []):
            full = _clean(_text(raw))
            if not full:
                continue
            bold = re.match(r"^(?:`[^`]+`\s*[—-]\s*)?\*\*(.+?)\*\*", raw, re.S)
            title = _clean(bold[1]).rstrip(".") if bold else _short(full)
            rows.append([label, title, "", "" if full.rstrip(".") == title else full])
        if heading in _PHASES:
            stages.append(_short(rows[start][1]) if len(rows) > start else "Нет данных")
    return rows, stages


def _plural(n, forms):
    return forms[2 if 11 <= n % 100 <= 14 else 0 if n % 10 == 1 else 1 if 2 <= n % 10 <= 4 else 2]


def build_catalog(root, data):
    """Build indexed filters and labels from exactly the rows shown in details."""
    root = Path(root)
    spine = {i["key"]: i for i in _records(data.get("spine")) if _text(i.get("key"))}
    route, stages = _roadmap(root, data, spine)
    child = data.get("standalone") or data.get("product_capabilities") or spine.get("capability", {}).get("state") == "catalog"
    if child:
        rows, path, labels = _product(root, data, spine)
    else:
        rows, path = _inventory(root)
        labels = {"Команды": ("команда", "команды", "команд"), "Роли": ("роль", "роли", "ролей"),
                  "Проверки": ("проверка", "проверки", "проверок")}
    totals = Counter(r[0] for r in rows)
    quick, counts = [], []
    for group, forms in labels.items():
        n = totals[group]
        if n:
            label = forms if isinstance(forms, str) else _plural(n, forms)
            quick.append(group)
            counts.append([str(n), label + (" инструмента" if group == "Команды" else "")])
    if rows and not labels:
        quick.append("")
        counts.append([str(len(rows)), _plural(len(rows), ("позиция", "позиции", "позиций")) + " в каталоге"])
    summary = " · ".join(" ".join(pair) for pair in counts[:2]).replace(" инструмента", "")
    examples = [r[1] for r in rows if not data.get("product_capabilities") or r[0] == "Доступны"]
    feature = _short(" · ".join(examples[:3])) if examples else "Нет подтверждённых возможностей"
    if not child and rows and _text(data.get("product_description")):
        feature = _short(_text(data["product_description"]).split(" — ", 1)[-1])
    return {"catalog": rows, "catPath": path if rows else "", "counts": counts, "quick": quick,
            "stages": stages, "route": route, "caps": summary or "Нет данных", "feature": feature}

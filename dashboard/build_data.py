#!/usr/bin/env python3
"""Сборщик показателей для продуктового пульта AI Ops Kit.

Пульт — это КАРТА ПРОДУКТА для владельца-продакта: видение → стратегия → карта
возможностей → роадмап → бэклог, метрики продукта и паспорт. Каждый блок ведёт в реальный
артефакт в репозитории (ссылка на GitHub). Числа — продуктовые (цели, исследования,
возможности, метрики), а не «здоровье движка».

Читает источники истины прямо из репозитория и открытые задачи из GitHub, складывает всё в
data.json рядом с index.html. Страница при открытии подтягивает этот файл.

Запуск из корня репозитория кита:

    python3 dashboard/build_data.py

Зависимости: PyYAML (для планов/решений) и пакет кита (для живых секций паспорта). Если их
нет — соответствующие блоки становятся null (пульт покажет «—»), а не выдумываются.
GitHub-задачи берутся через `gh`.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import io
import json
import os
import tempfile
import re
import subprocess
import shutil
import sys
import tarfile
from pathlib import Path

# Этот dev-сборщик поддерживает прежний запуск файлом из любого cwd.
# Локальный bootstrap относится только к этой точке входа и не устанавливает path-belt.
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import yaml
except Exception:  # noqa: BLE001
    yaml = None

YAML_ERROR = yaml.YAMLError if yaml else ValueError

CONTOUR_LABELS = {
    "product_strategy": "Стратегия",
    "research_decisions": "Исследования и решения",
    "planning_execution": "Планирование",
    "system_architecture": "Архитектура",
    "data_contracts": "Данные и контракты",
    "engineering_quality_security": "Инженерия · качество · безопасность",
    "delivery_operations": "Доставка и эксплуатация",
    "analytics_learning": "Аналитика и обучение",
}

PASSPORT_PATH = ".ai/project/context/product/PRODUCT_PASSPORT.md"
PASSPORT_LABELS = {
    "Repository и окружения": "Репозиторий и среды",
    "Owner и команда": "Владелец и команда",
    "Здоровье (продукт / технологии / delivery)": "Состояние продукта, проверок и поставки",
    "Текущий milestone и прогресс": "Текущая цель и прогресс",
}

# Продуктовый хребет: что показать карточками и в какой файл вести. Порядок = поток продукта.
SPINE = [
    ("vision",     "Видение",              "Куда идёт продукт и зачем",                 "VISION.md"),
    ("strategy",   "Стратегия · North Star","Центральное обещание и модель продукта",    "decisions/registry.yaml"),
    ("capability", "Карта возможностей",    "Что продукт умеет: built / wired / planned","docs/capability-map.md"),
    ("discovery",  "Исследования",          "Свидетельства, гипотезы, решения",          ".research"),
    ("roadmap",    "Роадмап",               "Четыре горизонта: сейчас → дальше → later", "ROADMAP.md"),
    ("backlog",    "Бэклог целей",          "Цели и работа, что берётся следующим",      "planning/plan.yaml"),
    ("metrics",    "Метрики продукта",      "North star, outcome-метрики, guardrails",   "context/product/ProductMetrics.md"),
    ("passport",   "Паспорт продукта",      "Для кого продукт, кто его ведёт и как идут дела", PASSPORT_PATH),
]


def local_source(root: Path, rel: str) -> Path:
    p = root / rel
    if not p.resolve().is_relative_to(root.resolve()):
        raise ValueError("Источник пульта выходит за пределы проекта")
    return p


def _read(root: Path, rel: str) -> str:
    p = local_source(root, rel)
    return p.read_text(encoding="utf-8") if p.exists() else ""


def console_paths(root: Path):
    """Необязательные пути пульта из `.ai-ops.yaml`. Нет ключа — пустой словарь."""
    text = _read(root, ".ai-ops.yaml")
    if not text.strip():
        return {}
    if not yaml:
        return {}
    try:
        doc = yaml.safe_load(text) or {}
    except Exception as exc:  # noqa: BLE001 — битые настройки не должны молча собрать пульт
        raise ValueError("product_console: настройки проекта не читаются") from exc
    if not isinstance(doc, dict) or "product_console" not in doc:
        return {}
    raw = doc.get("product_console")
    if not isinstance(raw, dict) or set(raw) - {"vision", "metrics", "passport"}:
        raise ValueError("product_console: допустимы vision, metrics и passport")
    paths = {}
    for key, value in raw.items():
        if (not isinstance(value, str) or not value.strip() or value.startswith("/")
                or ".." in Path(value).parts):
            raise ValueError("product_console: путь должен оставаться внутри проекта")
        local_source(root, value)
        paths[key] = value
    return paths


def source_rel(root: Path, key: str, standalone: bool):
    """Настроенный путь или первый известный файл. Настроенный отсутствующий путь не подменяется."""
    configured = console_paths(root).get(key)
    if configured:
        return configured
    defaults = {
        "vision": ("VISION.md", ".ai/project/context/product/ProductVision.md"),
        "metrics": ("context/product/ProductMetrics.md", ".ai/project/context/product/ProductMetrics.md"),
        "passport": (PASSPORT_PATH, "PRODUCT_PASSPORT.md", "context/product/PRODUCT_PASSPORT.md"),
    }[key]
    choices = defaults if standalone else defaults[:1]
    return next((rel for rel in choices if local_source(root, rel).is_file()), choices[0])


def _first(pattern, text, cast=str, default=None):
    m = re.search(pattern, text, re.MULTILINE)
    return cast(m.group(1)) if m else default


def repo_slug(root: Path):
    try:
        url = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=10, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return None
    m = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+)/([\w.-]+)", url.removesuffix(".git"))
    if not m:
        return None
    owner, name = m.group(1), m.group(2)
    return {"owner": owner, "name": name,
            "blob_base": f"https://github.com/{owner}/{name}/blob/main"}


def version(root: Path):
    p = local_source(root, "VERSION")
    return p.read_text(encoding="utf-8").strip() if p.exists() else None


def channel(root: Path):
    return _first(r"^channel:\s*([a-z_]+)", _read(root, "registry/release-claims.yaml"))


def product_name(root: Path):
    """Название из первого заголовка README текущего проекта."""
    heading = re.search(r"^#[ \t]+([^\n]+)", _read(root, "README.md"), re.MULTILINE)
    return heading.group(1).strip() if heading else None


def product_tagline(root: Path):
    """Ёмкая формулировка продукта — жирный подзаголовок под H1 в README + одно пояснение.

    Источник — README.md (реальный артефакт), не выдумка. Нет README → None.
    """
    readme = _read(root, "README.md")
    heading = re.match(r"#[ \t]+[^\n]+\n", readme)
    if not heading:
        return None
    intro = readme[heading.end():]
    # An introductory paragraph ends at a block boundary, even without a blank line.
    intro = re.split(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$", intro,
                     maxsplit=1, flags=re.MULTILINE)[0]
    intro = re.split(r"^(?: {4}|\t| {0,3}(?:#{1,6}(?:[ \t]|$)|>|[-*+] |\d+[.)] |`{3}|~{3}))", intro,
                     maxsplit=1, flags=re.MULTILINE)[0]
    paragraphs = re.split(r"\n[ \t]*\n", intro.strip())
    # Setext underlines and table separators both apply to the preceding line.
    for pos, paragraph in enumerate(paragraphs[:3]):
        if re.search(r"^ {0,3}(?:=+|-+|\|?[ \t]*:?-+:?(?:[ \t]*\|[ \t]*:?-+:?)+[ \t]*\|?)[ \t]*$", paragraph, re.MULTILINE):
            paragraphs = paragraphs[:pos]
            break
    if not paragraphs:
        return None
    nav = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", paragraphs[0])
    if nav in ("**Русский · English**", "**English · Русский**"):
        paragraphs = paragraphs[1:]
    if not paragraphs:
        return None
    lead = re.match(r"\*\*(.+?)\*\*", paragraphs[0], re.DOTALL)
    if not lead:
        return None
    tagline = " ".join(lead[1].split())
    following = paragraphs[0][lead.end():].strip() or (paragraphs[1] if len(paragraphs) > 1 else "")
    subtitle = re.split(r"(?<=[.!?])\s+", " ".join(following.split()), maxsplit=1)[0]
    return {"tagline": tagline, "subtitle": subtitle or None}


def _console_north_star(root: Path, standalone: bool):
    """North Star кита — dp-005; у дочки только её выбранный документ метрик."""
    if standalone:
        return (_metrics_detail(root, standalone=True) or {}).get("north_star")
    return north_star(root)


def north_star(root: Path):
    text = _read(root, "decisions/registry.yaml")
    if yaml:
        try:
            d = yaml.safe_load(text) or {}
        except Exception:  # noqa: BLE001 — битый yaml: падаем на regex-запасной путь
            d = {}
        if not isinstance(d, dict) or not isinstance(d.get("principles", []), list):
            return None
        for p in d.get("principles", []) or []:
            if isinstance(p, dict) and p.get("id") == "dp-005":
                return " ".join(str(p.get("principle", "")).split())
    return _north_star_lines(text)


def _north_star_lines(text: str):
    """Запасной путь без yaml: построчно, без регекса с вложенными повторами (ReDoS, CodeQL py/redos)."""
    lines = text.splitlines()
    inside = False
    for i, line in enumerate(lines):
        s = line.strip().removeprefix("- ").strip()
        key, _, value = s.partition(":")
        if key == "id":
            inside = value.strip() == "dp-005"
            continue
        if not inside or key != "principle" or value.strip() != ">":
            continue
        indent = len(line) - len(line.lstrip())
        body = []
        for nxt in lines[i + 1:]:
            if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                break
            body.append(nxt)
        return " ".join(" ".join(body).split()) or None
    return None


def passport(root: Path, *, authored_only=False, path=None):
    """Поля владельца берём из паспорта, машинные разделы обновляем при сборке."""
    path = path or PASSPORT_PATH
    try:
        from ai_ops_kit.planning import passport_generator as generator
    except ImportError:
        return None
    try:
        raw = {} if authored_only else generator.sections(root)
    except Exception as exc:  # noqa: BLE001 — поля владельца доступны и при отказе аудита
        print(f"[build_data] машинные разделы паспорта недоступны ({type(exc).__name__})", file=sys.stderr)
        raw = {}
    try:
        document = _read(root, path)
    except (OSError, UnicodeError):
        document = ""
    visible = re.sub(r"<!--.*?-->", "", document, flags=re.DOTALL)
    _, bodies = generator._split_sections(visible)
    authored = dict(bodies)
    for name in (authored if authored_only else generator.OWNER_SECTIONS):
        body = authored.get(name, "").strip()
        filled = bool(body) and not re.match(r"^[_*]*(?:неизвестно|unknown)\b", body, re.I)
        raw[name] = {"source": path, "state": "authored" if filled else "unknown",
                     "value": " ".join(body.split()) if filled else
                              ("Раздел не заполнен в паспорте." if document else "Файл паспорта недоступен.")}
    return [{"name": name, "label": PASSPORT_LABELS.get(name, name), **data}
            for name, data in raw.items()]


def passport_snapshot(root, sections, *, delivery, observations, field, plan):
    """Дополняем разделы теми же результатами, что показаны на главном экране."""
    if not sections:
        return sections
    rows = {s["name"]: dict(s) for s in sections}
    tech = (delivery or {}).get("tech") or {}
    release = (delivery or {}).get("release") or {}
    tag = release.get("tag")
    current = version(root)
    date = release.get("published_at")
    has_release = bool(tag and date)
    published = f"Опубликован {tag} ({date[:10]})." if has_release else "Сведения об опубликованном выпуске недоступны."
    release_state = "partial" if current or has_release else "unknown"
    rows["Версия и последний релиз"] = {
        "name": "Версия и последний релиз", "source": "VERSION, GitHub Releases",
        "state": "verified" if current and has_release else release_state,
        "value": (f"Версия в репозитории — {current}." if current else "Версия в репозитории неизвестна.")
                 + " " + published}

    health_key = "Здоровье (продукт / технологии / delivery)"
    n = ((observations or {}).get("aggregate") or {}).get("n")
    product = (f"Число замеров времени от постановки задачи до проверенного результата — {n}."
               if isinstance(n, int) else "Наблюдения о пользе продукта недоступны.")
    ci = (tech.get("detail") or "Результаты проверок недоступны.").strip()
    rows[health_key] = {
        "name": health_key, "label": PASSPORT_LABELS[health_key],
        "state": "partial" if isinstance(n, int) or tech.get("head") or has_release else "unknown",
        "source": "context/product/metric-observations.yaml, GitHub Actions, GitHub Releases",
        "value": f"{product} Общей оценки пользы пока нет. {ci} {published}"}

    maturity = _maturity_from_passport(sections) or {}
    if maturity.get("cls") == "EXISTING_PRODUCT":
        row = rows["Статус и зрелость"]
        row["display_value"] = "История разработки и состав репозитория указывают на существующий продукт."
        if maturity.get("commits") is not None and maturity.get("code_files") is not None:
            row["display_value"] += (f" В истории {maturity['commits']} коммитов, "
                                     f"в дереве {maturity['code_files']} файлов кода.")

    environment = rows.get("Repository и окружения")
    if environment:
        parts = [environment["value"].split(". Какое окружение")[0].rstrip(".") + "."]
        if "gh release create" in _read(root, ".github/workflows/release.yml"):
            parts.append("Рабочий процесс выпуска публикует версию проекта в GitHub Releases.")
        if "uses: actions/deploy-pages@" in _read(root, ".github/workflows/status-dashboard.yml"):
            parts.append("На GitHub Pages публикуется пульт. Среды подключённых продуктов "
                         "находятся в ведении их владельцев.")
        environment["display_value"] = " ".join(parts)
        environment["source"] = "структура репозитория, .github/workflows"

    milestone = (plan or {}).get("current_milestone") or {}
    target = rows.get("Текущий milestone и прогресс")
    if target and milestone.get("name"):
        goal = milestone.get("goal") or ""
        parts = [f"Цель — {milestone['name']}.", goal[:1].upper() + goal[1:]]
        linked = set(milestone.get("linked_goals") or [])
        goals_by_id = {g["id"]: g.get("outcome") for g in plan.get("goals", []) if g.get("id") in linked}
        if linked and set(goals_by_id) == linked and all(isinstance(oc, dict) and oc for oc in goals_by_id.values()):
            outcomes = [v for outcome in goals_by_id.values() for v in outcome.values()]
            if all(isinstance(v, bool) for v in outcomes):
                parts.append(f"В плане отмечено выполненными {sum(outcomes)} из {len(outcomes)} "
                             "результатов по связанным направлениям.")
        target.update(display_value=" ".join(filter(None, parts)), state="documented")

    risks = rows.get("Риски и зависимости")
    if field and risks:
        deps = risks["value"].split(" Продуктовые риски")[0]
        risks.update(source=f"{field['source']}, {risks['source']}", state="documented",
                     display_value=f"В полевом отчёте зафиксированы принятые работы. "
                                   f"Репозиториев — {field['repositories']}, участников — {field['people']}. "
                                   f"{field['note']} {deps}")
    return list(rows.values())


def _health_from_passport(sections):
    """Разобрать секцию «Здоровье» на три сигнала product/tech/delivery."""
    out = {"product": None, "tech": None, "delivery": None}
    if not sections:
        return out
    val = next((s["value"] for s in sections if s["name"].startswith("Здоровье")), "") or ""
    def sig(label):
        m = re.search(label + r"[^.]*?\*\*(Green|Yellow|Red|unknown)\*\*", val)
        if m:
            return m.group(1).lower()
        # Кит формулирует «нет вердикта» по-разному — все варианты читаем как unknown.
        if re.search(label + r"[^.]*?(неизвестно|недостаточно данных|нет вердикта)", val):
            return "unknown"
        return None
    out["product"] = sig("Продукт")
    out["tech"] = sig("Технологии")
    out["delivery"] = sig("Delivery") or "unknown"
    return out


def _maturity_from_passport(sections):
    if not sections:
        return None
    val = next((s["value"] for s in sections if s["name"].startswith("Статус")), "") or ""
    cls = _first(r"\*\*([A-Z_]+)\*\*", val)
    conf = _first(r"уверенность (\w+)", val)
    commits = _first(r"коммитов\s+([\d\s]+?)[,;]", val, lambda x: int(x.replace(" ", "")))
    files = _first(r"файлов кода\s+([\d\s]+)", val, lambda x: int(re.sub(r"\D", "", x)))
    return {"cls": cls, "confidence": conf, "commits": commits, "code_files": files}


def capability_map(root: Path):
    t = _read(root, "docs/capability-map.md")
    g = lambda label: _first(r"\|[^|\n]*" + re.escape(label) + r"[^|\n]*\|\s*\**(\d+)\**\s*\|", t, int)
    return {
        "commands": g("Команды владельца"),
        "gates": g("Quality gates — всего"),
        "enforced": g("из них enforced"),
        "advisory": g("из них advisory"),
        "roles": g("Роли в реестре"),
        "built_not_wired": g("built≠wired"),
        "planned": g("planned"),
    }


# Карта возможностей продукта: где искать (первый найденный файл) и как читать состояния строк.
CAPABILITY_MAP_PATHS = ("docs/capability-map.md", "docs/architecture/CAPABILITY_MAP.md",
                        "docs/CAPABILITY_MAP.md", "CAPABILITY_MAP.md")
CAPABILITY_STATES = (("🟢", "live", "в проде"), ("🟡", "limited", "ограниченно"),
                     ("⬜", "not_started", "не начато"), ("⛔", "forbidden", "запрещено намеренно"))


def capability_map_path(root: Path):
    return next((rel for rel in CAPABILITY_MAP_PATHS if local_source(root, rel).is_file()), None)


def product_capabilities(root: Path):
    """Возможности продукта из таблиц карты: строка с состоянием 🟢/🟡/⬜/⛔ — одна возможность.

    Разделы — заголовки «## …». Без единой такой строки — None (карта в другом формате)."""
    rel = capability_map_path(root)
    if not rel:
        return None
    sections, current = [], None
    for line in _read(root, rel).splitlines():
        head = re.match(r"^##\s+(.+?)\s*$", line)
        if head:
            current = {"title": re.sub(r"^\d+[.)]?\s*", "", head.group(1)), "rows": []}
            sections.append(current)
            continue
        if current is None or not line.startswith("|") or re.match(r"^\|\s*:?-", line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        state = next((key for mark, key, _ in CAPABILITY_STATES if any(mark in c for c in cells[1:2] or cells)), None)
        if not state or len(cells) < 2:
            continue
        name = re.sub(r"\*\*|`", "", cells[0]).strip()
        proof = re.sub(r"\*\*|`", "", cells[-1]).strip() if len(cells) > 2 else ""
        current["rows"].append({"name": name, "state": state, "proof": proof})
    sections = [s for s in sections if s["rows"]]
    if not sections:
        return None
    totals = {key: 0 for _, key, _ in CAPABILITY_STATES}
    for sec in sections:
        sec["counts"] = {key: sum(1 for r in sec["rows"] if r["state"] == key) for _, key, _ in CAPABILITY_STATES}
        for key, n in sec["counts"].items():
            totals[key] += n
    return {"path": rel, "totals": totals, "labels": {key: label for _, key, label in CAPABILITY_STATES},
            "sections": sections}


PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def work_now(plan, goal_titles=None):
    """Что сейчас в работе по плану: in_progress и заблокированные, по приоритету."""
    gs = goal_titles or {}
    rows = []
    for w in (plan or {}).get("work", []) or []:
        if w.get("status") not in ("in_progress", "blocked"):
            continue
        rows.append({"id": w.get("id"), "title": _russian_text(w.get("title")) or w.get("id"),
                     "priority": w.get("priority"), "status": w.get("status"),
                     "goal": gs.get(w.get("goal")),
                     "blocked_by": _russian_text(w.get("human_decision")) if w.get("status") == "blocked" else None})
    rows.sort(key=lambda r: (PRIORITY_ORDER.get(r["priority"], 9), r["status"] == "blocked"))
    return rows


def open_decisions(plan):
    """Чего ждём от людей: владельцу и команде.

    Источники: задачи `waiting_on_owner`; задачи в работе или заблокированные с
    `human_decision`, а также любые незакрытые с явным `decision_by: owner|team`
    (у задач в очереди `human_decision` — обычно заметка, а не вопрос); список
    `open_questions` плана (`title`, `detail`, `to: owner|team`) — для вопросов без задачи."""
    out = {"owner": [], "team": []}
    for w in (plan or {}).get("work", []) or []:
        if w.get("status") in ("done", "dropped"):
            continue
        if w.get("status") not in ("in_progress", "blocked", "waiting_on_owner") and not w.get("decision_by"):
            continue
        text = _russian_text(w.get("human_decision")) or (
            _russian_text(w.get("waiting_on")) if w.get("status") == "waiting_on_owner" else None)
        if not text:
            continue
        to = "team" if w.get("decision_by") == "team" else "owner"
        out[to].append({"title": _russian_text(w.get("title")) or w.get("id"), "detail": text, "work": w.get("id")})
    for q in (plan or {}).get("open_questions", []) or []:
        if not isinstance(q, dict) or not _russian_text(q.get("title")):
            continue
        to = "team" if q.get("to") == "team" else "owner"
        out[to].append({"title": _russian_text(q["title"]), "detail": _russian_text(q.get("detail")) or "", "work": None})
    return out


def discovery(root: Path):
    d = root / ".research"
    n = lambda sub, pat="*": len(list((d / sub).glob(pat))) if (d / sub).is_dir() else 0
    return {
        "evidence": n("evidence"),
        "decisions": n("decisions"),
        "requests": n("requests"),
        "experiments": len([p for p in (d / "experiments").glob("*") if p.is_dir()]) if (d / "experiments").is_dir() else 0,
    }


def next_action(root: Path):
    """Существующий next_work — единственный источник ранжирования пульта."""
    source = None
    try:
        engine = Path(__file__).resolve().parents[1]
        env = dict(os.environ, PYTHONPATH=str(engine))
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--next-action-json", "--repo", str(root)],
                                cwd=engine, env=env, capture_output=True, text=True, timeout=60)
        data = json.loads(result.stdout)
        source, rep = data["source"], data["report"]
        if (result.returncode or not rep.get("plan_present") or rep.get("plan_is_template")
                or rep.get("plan_errors") or (rep.get("roadmap") or {}).get("errors")):
            return {"state": "degraded", "source": source, "report": None,
                    "reason": rep.get("gap") or "план не прошёл проверку"}
        row = lambda x: {k: x.get(k) for k in ("id", "title", "why", "unblocks")} if x else None
        stale = rep.get("staleness") or {}
        view = {"next_best": row(rep.get("next_best")), "ready": [row(x) for x in rep.get("ready", [])[:3]],
                "staleness": {"plan_behind": bool(stale.get("plan_behind")), "unknown": bool(stale.get("error"))}}
        return {"state": "known", "source": source, "report": view}
    except Exception as exc:  # noqa: BLE001 — отказ источника показывается, не скрывается
        return {"state": "unavailable", "source": source, "report": None,
                "reason": f"следующая работа не определена ({type(exc).__name__})"}


def recent_changes(root: Path):
    """Git-изменения, а не заявление измеренного продуктового эффекта."""
    try:
        result = subprocess.run(["git", "-C", str(root), "log", "-3", "--format=%H%x00%s%x00%cI"],
                                capture_output=True, text=True, check=True, timeout=10)
        rows = [line.split("\0", 2) for line in result.stdout.splitlines()]
        return [{"sha": sha, "title": title, "date": date} for sha, title, date in rows]
    except Exception:  # noqa: BLE001 — отсутствие Git не подменяется пустой успешной историей
        return None


def _plan(root: Path, rel="planning/plan.yaml"):
    if not yaml or not rel:
        return None
    try:
        return yaml.safe_load(_read(root, rel)) or {}
    except Exception:  # noqa: BLE001
        return None


def _russian_text(value):
    return " ".join(value.split()) if isinstance(value, str) and re.search(r"[А-Яа-яЁё]", value) else None


def goals(plan, roadmap_text=""):
    gs = (plan or {}).get("goals", []) or []
    from collections import Counter
    c = Counter(g.get("status", "?") for g in gs)
    active = [g.get("id") for g in gs if g.get("status") == "active"]
    paused = [g.get("id") for g in gs if g.get("status") == "paused"]
    roadmap_titles = {gid: label for gid, label in _road_entries(roadmap_text) if gid}
    titles = {g["id"]: _russian_text(g.get("title")) or _russian_text(roadmap_titles.get(g["id"]))
              for g in gs if g.get("id") and g.get("status") in ("active", "paused")}
    return {"titles": titles, "total": len(gs), "achieved": c.get("achieved", 0),
            "active": c.get("active", 0), "paused": c.get("paused", 0),
            "active_list": active, "paused_list": paused}


def waiting_on_owner(plan):
    wk = (plan or {}).get("work", []) or []
    return [{"id": w.get("id"), "title": w.get("title") or w.get("id"),
             "waiting_on": w.get("waiting_on"), "human_decision": w.get("human_decision"), "evidence": w.get("evidence")}
            for w in wk if w.get("status") == "waiting_on_owner"]


# Три горизонта роадмапа для пульта: что показать и из какой секции ROADMAP.md взять.
# «Следующий результат» на пульт не выносим — он осознанно пуст (см. ROADMAP.md).
ROAD_HORIZONS = [
    ("now",   "Сейчас", "Сейчас"),
    ("next",  "Дальше", "Дальше"),
    ("later", "Позже",  "Later"),
]


def _road_entries(block: str):
    """Ёмкие названия направлений из буллитов секции — на понятном языке, без id и YAML.

    Жирный заголовок, в том числе после `` `goal-id` — ``, — готовое название направления.
    Без жирного заголовка берём фразу после id до конца первого предложения.
    """
    for m in re.finditer(r"^-\s+(.+?)(?=\n[ \t]*\n|\n-\s|\n\(|\n##\s|\Z)", block, re.DOTALL | re.MULTILINE):
        raw = " ".join(m.group(1).split())
        goal = re.match(r"^`([^`]+)`\s*[—-]\s*", raw)
        rest = raw[goal.end():] if goal else raw
        bold = re.match(r"\*\*(.+?)\*\*", rest)
        if bold:
            label = bold.group(1)
        else:
            label = re.split(r"(?<=[.!?])(?:\s|$)", rest, maxsplit=1)[0]
        label = label.replace("`", "").strip().rstrip(":—- .").strip()
        if label:
            yield goal.group(1) if goal else None, label


def _road_bullets(block: str, limit: int = 20):
    items = [label for _, label in _road_entries(block)]
    return {"items": items[:limit], "total": len(items)}


def roadmap(root: Path, path="ROADMAP.md"):
    text = _read(root, path)

    def section(title: str) -> str:
        m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.DOTALL | re.MULTILINE)
        return m.group(1) if m else ""

    out = []
    for key, label, sect in ROAD_HORIZONS:
        b = _road_bullets(section(sect))
        out.append({"key": key, "label": label, "items": b["items"], "total": b["total"]})
    return out


def product_metrics_status(root: Path, *, standalone=False):
    """Заполнен ли каталог метрик продукта, или это пустой шаблон."""
    t = _read(root, source_rel(root, "metrics", standalone))
    body = re.sub(r"^---.*?---", "", t, flags=re.DOTALL)          # срезать front-matter
    body = re.sub(r"^#.*$", "", body, flags=re.MULTILINE)         # срезать заголовки
    filled = bool(body.strip())
    return {"outcomes_filled": filled}


def _json_date(value):
    if isinstance(value, _dt.date):
        return value.isoformat()
    raise TypeError("Неподдерживаемое значение наблюдения")


def metric_observations(root: Path):
    """Снятые наблюдения продуктовых метрик (TTVO) из живых прогонов.

    Источник — context/product/metric-observations.yaml. Нет файла или нет PyYAML →
    None (пульт покажет «—», блок наблюдений скрыт), а не выдуманные числа.
    """
    if not yaml:
        return None
    text = _read(root, "context/product/metric-observations.yaml")
    if not text.strip():
        return None
    try:
        data = json.loads(json.dumps(yaml.safe_load(text) or {}, default=_json_date, allow_nan=False))
    except Exception:  # noqa: BLE001 — битый yaml: молчим, блок скрыт
        return None
    if not isinstance(data, dict) or not isinstance(data.get("aggregate") or {}, dict):
        return None
    obs = data.get("observations")
    if not isinstance(obs, list) or not obs:
        return None
    if any(not isinstance(row, dict) or not isinstance(row.get("metrics") or {}, dict) for row in obs):
        return None
    if any(not isinstance((row.get("metrics") or {}).get(key) or {}, dict)
           for row in obs for key in ("rework_rate", "post_merge_defect_rate")):
        return None
    return {
        "honest_note": data.get("honest_note"),
        "aggregate": data.get("aggregate"),
        "observations": obs,
        "guardrails": guardrail_windows(obs),
    }


def guardrail_windows(observations, now=None):
    """Истёкший срок без follow-up — не открытое окно и не ноль дефектов."""
    now = now or _dt.datetime.now(_dt.timezone.utc)
    pending, expired = 0, 0
    for obs in observations:
        for key in ("rework_rate", "post_merge_defect_rate"):
            item = (obs.get("metrics") or {}).get(key) or {}
            if item.get("status") != "observation_window_open":
                continue
            pending += 1
            try:
                start = _dt.datetime.fromisoformat(item["opened_at"].replace("Z", "+00:00"))
                end = start + _dt.timedelta(days=item.get("window_days", 7))
                expired += end <= now
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                pass
    return {"pending": pending, "expired": expired,
            "label": "итог не снят" if expired else ("окна открыты" if pending else "см. наблюдения")}


def field_readout(root: Path):
    """Читаем принятую owner-led когорту из опубликованного readout, отдельно от TTVO."""
    source = "qualification/FIRST-HOUR-READOUT-2026-10-05.md"
    text = _read(root, source)
    rows = []
    for line in text.splitlines():
        cells = [v.strip() for v in line.strip().strip("|").split("|")]
        if line.startswith("| ") and len(cells) == 5 and cells[0] != "Репозиторий":
            rows.append(dict(zip(("repo", "version", "result", "timing", "feedback"), cells)))
    people = _first(r"n_people=(\d+)", text, int)
    repos = _first(r"n_repositories=(\d+)", text, int)
    if not rows or people is None or repos != len(rows):
        return None
    return {"source": source, "people": people, "repositories": repos, "rows": rows,
            "note": "Один знакомый владелец; разные виды работ и начала отсчёта. "
                    "Общая медиана и причинный эффект Kit не установлены. "
                    "Строгие пороги первого часа ещё не подтверждены."}


def _github(root, slug, path, collection=None):
    """Read-only API через штатный gh; пагинация обязательна для runs/jobs."""
    cmd = ["gh", "api"]
    if collection:
        cmd += ["--paginate", "--slurp"]
    cmd += [f"repos/{slug}/{path}"]
    result = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=45, check=True)
    data = json.loads(result.stdout)
    if collection:
        if not isinstance(data, list) or not data:
            raise ValueError("API pages missing")
        values = [item for page in data for item in page[collection]]
        if any(len(values) != page["total_count"] for page in data):
            raise ValueError("API collection incomplete")
        return values
    return data


OK_CONCLUSIONS = {"success", "skipped", "neutral"}


def _ago(iso, now=None):
    try:
        then = _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return ""
    minutes = int(((now or _dt.datetime.now(_dt.timezone.utc)) - then).total_seconds() // 60)
    if minutes < 60:
        return f"{max(minutes, 1)} мин назад"
    if minutes < 48 * 60:
        return f"{minutes // 60} ч назад"
    return f"{minutes // 1440} дн назад"


def child_pulse(root: Path, github=None, head=None, behind=None):
    """Пульс проекта из GitHub Actions: проверки текущего main и последняя выкатка.

    Технологии — последние прогоны каждого workflow для HEAD main (push). Выкатка —
    последний прогон `.github/workflows/deploy.yml` на main: успех, какой коммит и
    насколько main ушёл вперёд. Нет данных — честное «unknown», а не зелёный."""
    github = github or _github
    unknown_tech = {"state": "unknown", "label": "результаты недоступны",
                    "detail": "Не удалось прочитать проверки GitHub Actions для текущего main."}
    out = {"tech": unknown_tech, "release": None, "deploy": None}
    repo = repo_slug(root)
    if not repo:
        return out
    slug = f"{repo['owner']}/{repo['name']}"
    try:
        head = head or subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                                      text=True, timeout=10, check=True).stdout.strip()
        runs = github(root, slug, f"actions/runs?head_sha={head}&per_page=100", "workflow_runs")
        latest = {}
        for r in runs:
            # Проверки самого коммита — прогоны по push; сигналы и выкатка (workflow_run) — не проверки.
            if r.get("head_branch") != "main" or r.get("event") != "push":
                continue
            if r.get("path", "").endswith("/deploy.yml") or r.get("path", "").endswith("/product-console.yml"):
                continue
            key = r.get("path") or r.get("name")
            if key not in latest or (r["id"], r.get("run_attempt", 1)) > (latest[key]["id"], latest[key].get("run_attempt", 1)):
                latest[key] = r
        latest = {k: r for k, r in latest.items() if not (r["status"] == "completed" and r["conclusion"] == "skipped")}
        if latest:
            completed = [r for r in latest.values() if r["status"] == "completed"]
            failures = {"failure", "timed_out", "startup_failure"}
            failed = [r["name"] for r in completed if r["conclusion"] in failures]
            pending = [r["name"] for r in latest.values() if r["status"] != "completed"]
            queued = [r["name"] for r in latest.values() if r["status"] in {"queued", "waiting", "pending", "requested"}]
            cancelled = [r["name"] for r in completed if r["conclusion"] == "cancelled"]
            unconfirmed = [r["name"] for r in completed
                           if r["conclusion"] not in OK_CONCLUSIONS | failures | {"cancelled"}]
            total = len(latest)
            passed = total - len(failed) - len(pending) - len(cancelled) - len(unconfirmed)
            if failed:
                state, label = "red", f"упало: {', '.join(sorted(failed)[:3])}"
            elif pending:
                activity = "проверки ожидают запуска" if len(queued) == len(pending) else "идут проверки"
                state, label = "yellow", f"{activity} · {passed} из {total} готовы"
            elif unconfirmed:
                state, label = "unknown", "результат проверок не подтверждён"
            elif cancelled:
                state, label = "yellow", "проверки отменены · нет итогового результата"
            else:
                state, label = "green", f"main зелёный · {total} из {total} проверок"
            out["tech"] = {"state": state, "label": label,
                           "detail": f"Проверки GitHub Actions для main {head[:8]}: прошло {passed}, "
                                     f"упало {len(failed)}, идёт {len(pending) - len(queued)}, ожидает {len(queued)}, "
                                     f"отменено {len(cancelled)}, "
                                     f"без результата {len(unconfirmed)}.",
                           "sources": [{"name": r["name"], "url": r["html_url"], "attempt": r.get("run_attempt", 1)}
                                       for r in sorted(latest.values(), key=lambda r: r["name"])]}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    try:
        if not local_source(root, ".github/workflows/deploy.yml").is_file():
            return out
        runs = github(root, slug, "actions/workflows/deploy.yml/runs?branch=main&per_page=20", "workflow_runs")
        done = [r for r in runs if r["status"] == "completed" and r["conclusion"] not in ("skipped", "cancelled")]
        running = any(r["status"] != "completed" for r in runs)
        if not done:
            return out
        last = max(done, key=lambda r: r["id"])
        ok = [r for r in done if r["conclusion"] == "success"]
        live = max(ok, key=lambda r: r["id"]) if ok else None
        if behind is None and live:
            behind = int(subprocess.run(["git", "rev-list", "--count", f"{live['head_sha']}..{head}"], cwd=root,
                                        capture_output=True, text=True, timeout=10, check=True).stdout.strip() or 0)
        when = _ago(last.get("updated_at") or last.get("created_at"))
        if last["conclusion"] != "success":
            state, label = "red", f"выкатка упала · {when}"
        elif running:
            state, label = "yellow", "идёт выкатка"
        elif behind:
            state, label = "yellow", f"на проде main без {behind} коммит(ов)"
        else:
            state, label = "green", f"на проде текущий main · {when}"
        out["deploy"] = {"state": state, "label": label, "url": last["html_url"],
                         "sha": (live or last)["head_sha"][:8], "behind": behind,
                         "detail": f"Последняя выкатка: {last['conclusion']}, {when}. На проде {(live or {}).get('head_sha', '—')[:8]}"
                                   + (f", main впереди на {behind}." if behind else ".")}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    return out


def delivery_evidence(root: Path):
    """Результаты точного main SHA и опубликованный выпуск, а не inventory паспорта."""
    repo = repo_slug(root)
    unknown = {"state": "unknown", "label": "результаты недоступны",
               "detail": "Не удалось прочитать результаты GitHub Actions для текущего SHA."}
    out = {"tech": unknown, "release": None}
    if not repo:
        return out
    slug = f"{repo['owner']}/{repo['name']}"
    try:
        releases = _github(root, slug, "releases?per_page=10")
        published = [r for r in releases if not r["draft"] and not r["prerelease"]
                     and r.get("published_at") and r.get("html_url") and r.get("tag_name")]
        if published:
            r = max(published, key=lambda r: r["published_at"])
            out["release"] = {"tag": r["tag_name"], "published_at": r["published_at"],
                              "url": r["html_url"], "notes": r.get("body") or ""}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                              text=True, timeout=10, check=True).stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            raise ValueError("HEAD missing")
        runs = _github(root, slug, f"actions/runs?head_sha={head}&per_page=100", "workflow_runs")
        policy = json.loads(_read(root, "quality/premerge-checks.json"))
        required = {k: list(policy[k]) for k in ("package-quality.yml", "docs.yml")}
        # Два PR-only jobs штатно skipped на push; это не успех и не применимый main-гейт.
        config = yaml.safe_load(_read(root, ".github/workflows/package-quality.yml"))
        for name, job in config["jobs"].items():
            if job.get("if") == "github.event_name == 'pull_request'":
                required["package-quality.yml"].remove(name)
        for name in ("nightly-quality.yml", "nightly-coverage.yml"):
            config = yaml.safe_load(_read(root, f".github/workflows/{name}"))
            required[name] = list(config["jobs"])
        passed, total, failures, pending, sources = 0, sum(map(len, required.values())), [], [], []
        for workflow, names in required.items():
            candidates = [r for r in runs if r["path"] == f".github/workflows/{workflow}"
                          and r["head_sha"] == head and r["event"] in {"push", "schedule", "workflow_dispatch"}
                          and r["head_branch"] == "main"
                          and r["repository"]["full_name"] == slug]
            if not candidates:
                pending.append(workflow)
                continue
            run = max(candidates, key=lambda r: (r["id"], r["run_attempt"]))
            sources.append({"name": workflow, "url": run["html_url"], "attempt": run["run_attempt"]})
            jobs = _github(root, slug, f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100", "jobs")
            for name in names:
                matches = [j for j in jobs if j["name"] == name and j["head_sha"] == head
                           and j["run_id"] == run["id"] and j["run_attempt"] == run["run_attempt"]]
                if len(matches) != 1:
                    pending.append(name)
                elif matches[0]["status"] != "completed":
                    pending.append(name)
                elif matches[0]["conclusion"] == "success":
                    passed += 1
                else:
                    failures.append(name)
            if run["status"] != "completed":
                pending.append(workflow)
            elif run["conclusion"] != "success":
                failures.append(workflow)
        state = "red" if failures else ("yellow" if pending else "green")
        details = []
        if failures:
            details.append("Завершились без успеха: " + ", ".join(failures) + ".")
        if pending:
            details.append("Ожидаем результат: " + ", ".join(pending) + ".")
        out["tech"] = {"state": state, "head": head, "passed": passed, "total": total,
                       "label": ("есть сбои" if failures else ("ожидаем проверки" if pending
                                  else f"{passed}/{total} пройдено")),
                       "detail": f"Текущий main {head[:7]}: {passed}/{total} проверок качества, документации, "
                                 "покрытия и тяжёлых гейтов. PR-only проверки здесь не учитываются. "
                                 + (" ".join(details) if details else "Все завершены успешно."),
                       "sources": sources}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError, YAML_ERROR):
        pass
    return out


def open_issues(root: Path):
    try:
        out = subprocess.run(["gh", "issue", "list", "--state", "open", "--limit", "40",
                              "--json", "number,title,labels,updatedAt,body"],
                             cwd=root, capture_output=True, text=True, timeout=30, check=True).stdout
    except Exception as exc:  # noqa: BLE001
        print(f"[build_data] задачи не собраны ({exc.__class__.__name__})", file=sys.stderr)
        return None
    raw = json.loads(out or "[]")
    res = []
    for it in raw:
        labels = {l["name"] for l in it.get("labels", [])}
        body = it.get("body") or ""
        # work-item и эпик-направление несут разные sync-маркеры в теле — различаем по ним,
        # чтобы work-items (реализация) не засоряли список направлений/улучшений владельца.
        if re.search(r"<!--\s*roadmap-sync:\s*work:", body):
            kind, kru = "work", "work-item"
        elif "roadmap-direction" in labels:
            kind, kru = "dir", "направление"
        elif "enhancement" in labels:
            kind, kru = "enh", "улучшение"
        else:
            kind, kru = "task", "задача"
        title = re.sub(r"^\[[^\]]+\]\s*", "", it["title"]).strip()
        res.append({"id": it["number"], "title": title, "kind": kind,
                    "kind_ru": kru, "updated": it["updatedAt"][:10]})
    order = {"dir": 0, "enh": 1, "task": 2, "work": 3}
    res.sort(key=lambda x: (order[x["kind"]], x["updated"]))
    return res


def tech_dimensions(root: Path):
    """Здоровье «Технологии» по направлениям — на воспроизводимых статических гейтах.

    Архитектура — кольцо зависимостей (`packages/layering.yaml -> mutual_pairs`).
    Код — ратчет размера модулей (`packages/module-size-baseline.yaml -> ceilings`).
    Документация — резолвятся ли ссылки из `docs/index.md` (лёгкий сигнал охвата).
    Чего измерить не можем — честно `unknown`, а не зелёное.
    """
    dims = []

    lay = _read(root, "packages/layering.yaml")
    mp = _first(r"mutual_pairs:\s*(\d+)", lay, int)
    dims.append({"key": "architecture", "label": "Архитектура",
                 "state": ("green" if mp == 0 else "amber") if mp is not None else "unknown",
                 "detail": (f"кольцо зависимостей = DAG (взаимных пар {mp})" if mp == 0
                            else f"взаимных пар: {mp}") if mp is not None else "не измерено",
                 "source": "packages/layering.yaml"})

    thr, n = "700", None
    if yaml:
        try:
            ms = yaml.safe_load(_read(root, "packages/module-size-baseline.yaml")) or {}
            n = len(ms["ceilings"]) if isinstance(ms.get("ceilings"), dict) else None
            thr = str(ms.get("threshold", thr))
        except Exception:  # noqa: BLE001
            n = None
    dims.append({"key": "code", "label": "Код",
                 "state": ("green" if n == 0 else "amber") if n is not None else "unknown",
                 "detail": f"монолитов ≥{thr} строк: {n}" if n is not None else "не измерено",
                 "source": "packages/module-size-baseline.yaml"})

    idx = _read(root, "docs/index.md")
    if idx:
        links = re.findall(r"\]\(([^)#]+\.md)(?:#[^)]*)?\)", idx)
        rel = [ln for ln in links if not ln.startswith(("http://", "https://"))]
        missing = [ln for ln in rel if not (root / "docs" / ln).exists() and not (root / ln).exists()]
        dims.append({"key": "docs", "label": "Документация",
                     "state": "green" if not missing else "amber",
                     "detail": f"ссылок индекса: {len(rel)}, битых: {len(missing)}",
                     "source": "docs/index.md"})
    else:
        dims.append({"key": "docs", "label": "Документация", "state": "unknown",
                     "detail": "нет docs/index.md", "source": "docs/index.md"})
    return dims


def current_focus(plan):
    """Активное направление и прогресс по его исходам — «где мы на текущем деле»."""
    gs = (plan or {}).get("goals", []) or []
    active = [g for g in gs if g.get("status") == "active"]
    if not active:
        return None
    g = active[0]
    oc = g.get("outcome") if isinstance(g.get("outcome"), dict) else {}
    outcomes = [{"key": k, "done": bool(v)} for k, v in oc.items()]
    reached = sum(1 for o in outcomes if o["done"])
    return {"id": g.get("id"), "title": _russian_text(g.get("title")), "reached": reached, "total": len(outcomes), "outcomes": outcomes}


def field_evidence(root: Path):
    rc = _read(root, "registry/release-claims.yaml")
    block = rc.split("field_evidence:", 1)[-1]
    block = re.split(r"\n[a-z_]+:", block, maxsplit=1)[0]
    entries, order, cur = {}, [], None
    for line in block.splitlines():
        r = re.match(r"\s+-\s+repo:\s*([\w.-]+)", line)
        if r:
            cur = r.group(1)
            entries.setdefault(cur, {"repo": cur, "versions": [], "outcome": "ok"})
            if cur not in order:
                order.append(cur)
            continue
        if cur:
            v = re.match(r"\s+version:\s*([\w.-]+)", line)
            if v:
                entries[cur]["versions"].append(v.group(1))
    return [entries[r] for r in order]


def children_registered(root: Path):
    d = root / "registry" / "child-registrations"
    return len([p for p in d.glob("*.yaml")]) if d.is_dir() else 0


def contours(root: Path):
    text = _read(root, "registry/product-operating-model.yaml")
    m = re.search(r"^cycle:\n((?:\s+-\s+\w+\n)+)", text, re.MULTILINE)
    ids = re.findall(r"-\s+(\w+)", m.group(1)) if m else list(CONTOUR_LABELS)
    return [{"id": c, "label": CONTOUR_LABELS.get(c, c)} for c in ids]


def _demd(s):
    """Снять markdown-разметку жирного/курсива — текст в модалке показывается как есть."""
    if not s:
        return s
    def prose(text):
        for marker in ("**", "__", "*", "_"):
            pair = re.escape(marker)
            text = re.sub(r"(?<![\w\\])" + pair + r"(?=\S)(.+?)(?<=\S)" + pair + r"(?!\w)", r"\1", text, flags=re.S)
        return text
    parts, offset = [], 0
    for code in re.finditer(r"(`+)(.*?)\1", s, re.S):
        parts.extend((prose(s[offset:code.start()]), code.group(2)))
        offset = code.end()
    return "".join(parts) + prose(s[offset:])


def _vision_detail(root: Path, *, standalone=False):
    """Содержимое модалки «Видение»: вступление + принципы из найденного документа."""
    t = _read(root, source_rel(root, "vision", standalone))
    if not t:
        return None
    intro = None
    m = re.search(r"^#\s+.+?\n+(.+?)(?=\n##\s)", t, re.DOTALL)
    if m:
        intro = _demd(" ".join(m.group(1).split()))
    principles = []
    pm = re.search(r"^## Принципы\n(.*?)(?=\n##\s)", t, re.DOTALL | re.MULTILINE)
    if pm:
        for b in re.finditer(r"^\d+\.\s+\*\*(.+?)\*\*\s*(.*?)(?=\n\d+\.\s|\Z)",
                             pm.group(1), re.DOTALL | re.MULTILINE):
            name = _demd(b.group(1).strip().rstrip("."))
            rest = _demd(" ".join(b.group(2).split()))
            rest = re.split(r"(?<=[.])\s", rest)[0] if rest else ""
            principles.append({"name": name, "desc": rest})
    return {"intro": intro, "principles": principles}


def _metrics_detail(root: Path, *, standalone=False):
    """Содержимое модалки «Метрики продукта» из ProductMetrics.md."""
    t = _read(root, source_rel(root, "metrics", standalone))
    if not t:
        return None
    ns = None
    m = re.search(r"^## North star\n+\*\*(.+?)\*\*\s*(.*?)(?=\n##\s|\Z)", t, re.DOTALL | re.MULTILINE)
    if m:
        ns = _demd(re.split(r"(?<=[.])\s", " ".join((m.group(1) + " " + m.group(2)).split()))[0])
    note = None
    bm = re.search(r"((?:^>.*\n?)+)", t, re.MULTILINE)
    if bm:
        note = " ".join(re.sub(r"^>\s?", "", bm.group(1), flags=re.MULTILINE).split())
        note = note.replace("**", "")  # снять markdown-жирный — в модалке текст показывается как есть
    outcomes = []
    om = re.search(r"^## Outcome metrics\n(.*?)(?=\n##\s|\Z)", t, re.DOTALL | re.MULTILINE)
    if om:
        for b in re.finditer(r"^-\s+\*\*(.+?)\*\*\s*(.*?)(?=\n-\s|\Z)",
                             om.group(1), re.DOTALL | re.MULTILINE):
            name = _demd(b.group(1).strip())
            rest = _demd(" ".join(b.group(2).split()).lstrip("—- ").strip())
            if len(rest) > 150:
                rest = rest[:148].rstrip() + "…"
            outcomes.append({"name": name, "desc": rest})
    return {"north_star": ns, "unmeasured_note": note, "outcomes": outcomes}


def build_modals(root: Path, *, roadmap_data, goals_data, waiting, capmap, obs, standalone=False):
    """Содержимое модальных окон для пяти разделов карты продукта.

    Каждый раздел ведёт в реальный артефакт (`path` → ссылка на репозиторий внутри модалки).
    Текст берётся из артефактов; чего в артефакте нет — того нет и в модалке, не выдумываем.
    """
    def norm(items):
        return [i if isinstance(i, dict) else {"name": i} for i in items]

    modals = {}

    vis = _vision_detail(root, standalone=standalone)
    if vis:
        secs = []
        if vis["principles"]:
            secs.append({"h": "Принципы", "list": vis["principles"]})
        modals["vision"] = {"title": "Видение", "path": source_rel(root, "vision", standalone),
                            "lead": vis["intro"], "sections": secs}

    cm = capmap or {}
    modals["capability"] = {
        "title": "Карта возможностей", "path": "docs/capability-map.md",
        "lead": "Достоверная витрина «что продукт умеет прямо сейчас» — выведена из реестров и "
                "кода при генерации, а не написана руками.",
        "sections": [{"h": "Сводка", "list": [
            {"name": "Команды владельца", "desc": str(cm.get("commands", "—"))},
            {"name": "Quality gates", "desc": f"{cm.get('gates','—')} "
                f"(enforced {cm.get('enforced','—')} · advisory {cm.get('advisory','—')})"},
            {"name": "Роли в реестре", "desc": str(cm.get("roles", "—"))},
            {"name": "built ≠ wired", "desc": str(cm.get("built_not_wired", "—"))},
            {"name": "planned / unsupported", "desc": str(cm.get("planned", "—"))},
        ]}]}

    modals["roadmap"] = {
        "title": "Роадмап", "path": "ROADMAP.md",
        "lead": "Куда движется продукт — три горизонта. «Следующий результат» осознанно один за раз.",
        "sections": [{"h": f"{h['label']} · {h.get('total', len(h['items']))}",
                      "list": norm(h["items"])} for h in (roadmap_data or [])]}

    g = goals_data or {}
    bsec = []
    titles = g.get("titles") or {}
    for key, heading in (("active_list", "В работе"), ("paused_list", "На паузе")):
        if g.get(key):
            bsec.append({"h": heading, "list": [
                {"name": titles.get(gid) or "Название цели пока не указано"} for gid in g[key]]})
    if waiting:
        bsec.append({"h": "Ждёт решения владельца", "list": [
            {"name": _russian_text(w.get("human_decision")) or "Решение владельца пока не сформулировано",
             "desc": _russian_text(w.get("title")) or _russian_text(w.get("waiting_on")) or ""}
            for w in waiting]})
    modals["backlog"] = {
        "title": "Бэклог целей", "path": "planning/plan.yaml",
        "lead": f"{g.get('achieved','—')} из {g.get('total','—')} целей достигнуто · "
                f"{g.get('active',0)} в работе · {g.get('paused',0)} на паузе.",
        "sections": bsec}

    md = _metrics_detail(root, standalone=standalone)
    agg = (obs or {}).get("aggregate") if obs else None
    msec = []
    if md and md.get("outcomes"):
        msec.append({"h": "Показатели продукта" if standalone else "Пять метрик семейства TTVO", "list": md["outcomes"]})
    if agg:
        msec.append({"h": f"Ранний тренд (n={agg.get('n','—')})", "list": [
            {"name": "Идея → проверенный результат (медиана)", "desc": agg.get("median_intent_to_verified", "—")},
            {"name": "Диапазон", "desc": agg.get("range", "—")},
            {"name": "Без ручной доводки", "desc": agg.get("verified_pr_rate", "—")},
            {"name": "Вмешательств человека", "desc": agg.get("human_intervention_rate", "—")},
        ]})
        windows = (obs or {}).get("guardrails") or {}
        msec.append({"h": "Переделки и дефекты", "list": [
            {"name": windows.get("label", "итог не проверен"),
             "desc": f"Истекло окон без записанного итога: {windows.get('expired', 0)}. "
                     "Истечение семи дней само по себе не подтверждает отсутствие дефектов."}]})
    field = field_readout(root)
    if field:
        msec.append({"h": f"Реальные дочки · {field['repositories']} репо · {field['people']} владелец",
                     "list": [{"name": row["repo"], "desc": f"{row['result']}. {row['timing']}. "
                               f"Польза / помощь: {row['feedback']}"} for row in field["rows"]]})
        msec.append({"h": "Границы полевого результата", "list": [{"name": field["note"]}]})
    modals["metrics"] = {
        "title": "Метрики продукта", "path": source_rel(root, "metrics", standalone),
        "lead": (md or {}).get("north_star"),
        "note": ((obs or {}).get("honest_note") or (md or {}).get("unmeasured_note")) if standalone else ("TTVO: отдельная малая выборка полигонов, сентябрь 2026. "
                 "Принятые работы в реальных дочках показаны отдельно. "
                 "Активное время человека, полная стоимость и причинная экономия не измерены."
                 if agg or field else (md or {}).get("unmeasured_note")),
        "sections": msec}

    return modals


def build_spine(root: Path, metrics_filled: bool, passport_sections=None, *, standalone=False):
    out = []
    for key, title, desc, path in SPINE:
        if standalone and key in ("vision", "metrics", "passport"):
            path = source_rel(root, key, standalone=True)
        exists = (root / path).exists()
        if key == "capability":
            state = "generated"
        elif key == "passport" and (root / path).is_file():
            owner_states = [row["state"] for row in passport_sections or [] if row.get("source") == path]
            state = "filled" if owner_states and all(s == "authored" for s in owner_states) else "template"
        elif key == "metrics":
            state = "filled" if metrics_filled else "template"
        else:
            state = "filled" if exists else "missing"
        out.append({"key": key, "title": title, "desc": desc, "path": path, "state": state})
    return out


def upcoming_release_notes(root: Path, plan, repo):
    """Тексты запланированных фрагментов из дерева Git. Неполный набор не показываем."""
    if not isinstance(plan, dict) or plan.get("cycle_state") != "planned" or plan.get("composition_available") is not True:
        return None
    if not repo or plan.get("repository") != f"{repo['owner']}/{repo['name']}":
        return None
    source = plan.get("source")
    sha = source.get("sha") if isinstance(source, dict) else None
    target = plan.get("target_version")
    fragments = plan.get("fragments")
    digests = plan.get("input_digests")
    if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha)
            and isinstance(target, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", target)
            and isinstance(fragments, dict) and fragments and isinstance(digests, dict)):
        return None
    entries = []
    matched = set()
    try:
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, timeout=10, stderr=subprocess.DEVNULL)
        if head.decode().strip() != sha:
            return None
        archive = subprocess.check_output(["git", "archive", "--format=tar", sha, "--", "newsfragments"],
                                          cwd=root, timeout=15, stderr=subprocess.DEVNULL)
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tree:
            for kind, slugs in fragments.items():
                if not isinstance(kind, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", kind) or not isinstance(slugs, list):
                    return None
                for slug in slugs:
                    if not isinstance(slug, str) or not re.fullmatch(r"[\w-][\w.-]*", slug):
                        return None
                    path = f"newsfragments/{slug}.{kind}.md"
                    if kind == "misc" and path not in digests:
                        path = f"newsfragments/{slug}.md"
                    if path in matched or path == "newsfragments/README.md" or path not in digests:
                        return None
                    member = tree.getmember(path)
                    if not member.isfile():
                        return None
                    raw = tree.extractfile(member).read()
                    if hashlib.sha256(raw).hexdigest() != digests[path]:
                        return None
                    text = raw.decode("utf-8").strip()
                    if not text:
                        return None
                    entries.append({"kind": kind, "text": text, "path": path})
                    matched.add(path)
    except (KeyError, OSError, subprocess.SubprocessError, tarfile.TarError, UnicodeError):
        return None
    return {"source_sha": sha, "target_version": target, "entries": entries} if entries else None


def kit_outcome_coverage(root):
    """Only the aggregate belongs in the public product console."""
    from ai_ops_kit.intelligence import knowledge_graph, product_scorecard
    if not (root / "features").is_dir():
        return None
    try:
        metric = product_scorecard.evidence_backed_outcome_rate(knowledge_graph.build_graph(root), root)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if metric["measured"]:
        return {key: metric[key] for key in ("numerator", "denominator")}
    return None


def build(root: Path, *, release_plan=None, standalone=False) -> dict:
    road_path = "ROADMAP.md"
    if standalone:
        from ai_ops_kit.planning import delivery_plan, roadmap as roadmap_model
        local_source(root, ".ai-ops.yaml")
        local_source(root, delivery_plan.plan_rel(root))
        road_path = roadmap_model.roadmap_rel(root)
        local_source(root, road_path)
    action = next_action(root)
    plan = _plan(root, action.get("source"))
    if standalone and (action["state"] != "known" or delivery_plan.is_template(plan)):
        plan = None
    passport_path = source_rel(root, "passport", standalone)
    psections = (passport(root, authored_only=True, path=passport_path) if standalone
                 else passport(root))
    pm = product_metrics_status(root, standalone=standalone)
    capmap = capability_map(root)
    road = roadmap(root) if not standalone else roadmap(root, road_path)
    road_text = _read(root, road_path)
    if standalone:
        entries = _road_entries(road_text)
        if not road_text or any(delivery_plan.is_placeholder_goal(gid) for gid, _ in entries):
            road = []
    g = goals(plan, road_text)
    waiting = waiting_on_owner(plan)
    obs = metric_observations(root)
    delivery = child_pulse(root) if standalone else delivery_evidence(root)
    field = field_readout(root)
    has_git = not standalone or (root / ".git").exists()
    repo = repo_slug(root) if has_git else None
    health = _health_from_passport(psections)
    health["tech"] = ((delivery or {}).get("tech") or {}).get("state") or "unknown"
    if not standalone:
        psections = passport_snapshot(root, psections, delivery=delivery, observations=obs, field=field, plan=plan)
    caps = product_capabilities(root) if standalone else None
    data = {
        "product_capabilities": caps,
        "outcome_coverage": None if standalone else kit_outcome_coverage(root),
        # Сводка использования из прода: сборщик её не знает, подставляет сервер проекта при показе.
        "live_metrics": None,
        "work_now": work_now(plan, g["titles"]) if plan else None,
        "decisions": open_decisions(plan) if plan else None,
        "release_plan": release_plan,
        "upcoming_release_notes": upcoming_release_notes(root, release_plan, repo),
        "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "repo": repo,
        "version": version(root),
        "channel": channel(root),
        "maturity": _maturity_from_passport(psections),
        "north_star": _console_north_star(root, standalone),
        "product_name": product_name(root),
        "product_description": None if standalone else "AI Ops Kit — напарник продуктовой команды: помогает выполнять задачи, проверять результат и сохранять принятые решения.",
        "product_tagline": product_tagline(root),
        "spine": build_spine(root, pm["outcomes_filled"], psections, standalone=standalone),
        "capability_map": capmap,
        "discovery": discovery(root),
        "metrics": {
            "north_star_defined": bool(_console_north_star(root, standalone)),
            "outcomes_filled": pm["outcomes_filled"],
            "observations": obs,
            "health": health,
            "tech_dimensions": tech_dimensions(root),
            "delivery_evidence": delivery,
            "field_readout": field,
        },
        "goals": g,
        "current_focus": current_focus(plan),
        "next_action": action, "recent_changes": recent_changes(root) if has_git else None,
        "waiting_on_owner": waiting,
        "roadmap": road,
        "issues": None if standalone else open_issues(root),
        "field_evidence": field_evidence(root),
        "reach_registered": children_registered(root),
        "passport_sections": psections,
        "contours": contours(root),
        "modals": build_modals(root, roadmap_data=road, goals_data=g,
                               waiting=waiting, capmap=capmap, obs=obs, standalone=standalone),
    }

    if caps:
        # Карта возможностей продукта найдена: ссылка и окно ведут на неё, а не на сводку реестров кита.
        labels = caps["labels"]
        for item in data["spine"]:
            if item["key"] == "capability":
                item.update(path=caps["path"], state="filled")
        t = caps["totals"]
        data["modals"]["capability"] = {
            "title": "Карта возможностей", "path": caps["path"],
            "lead": " · ".join(f"{labels[k]}: {n}" for k, n in t.items() if n),
            "sections": [{"h": f"{sec['title']} · {sec['counts']['live']} из {len(sec['rows'])} в проде", "list": [
                {"name": r["name"], "desc": labels[r["state"]] + (f" — {r['proof']}" if r["proof"] else "")}
                for r in sec["rows"]]} for sec in caps["sections"]]}

    recent = data["recent_changes"] or []
    if repo and recent and re.fullmatch("[0-9a-f]{40}", recent[0].get("sha", "")):
        data["repo"] = dict(repo, blob_base=repo["blob_base"].rsplit("/", 1)[0] + "/" + recent[0]["sha"])
    if standalone:
        data["standalone"] = True
        if plan is None:
            data.update(goals=None, waiting_on_owner=None)
        if not (root / "registry/child-registrations").is_dir():
            data["reach_registered"] = None
        for item in data["spine"]:
            key = item["key"]
            if key == "roadmap":
                item["path"] = road_path
                item["state"] = "filled" if any(h["items"] for h in road) else "template"
            if key == "backlog" and action.get("source"):
                item["state"] = "filled" if plan else "template"
                item["path"] = action["source"]
            if key == "capability" and not caps and not local_source(root, item["path"]).is_file():
                alternate = capability_map_path(root)
                if alternate:
                    nonempty = bool(_read(root, alternate).strip())
                    item.update(path=alternate, state="documented" if nonempty else "template")
                    data["modals"][key] = {"title": item["title"], "lead": (
                        "Карта найдена. Сводка по состояниям недоступна." if nonempty else "Карта пока пуста.")}
            modal = data["modals"].get(key)
            child_doc = {"vision": "ProductVision", "metrics": "ProductMetrics"}.get(key)
            configured = console_paths(root).get(key) if child_doc else None
            default_path = next(path for entry, _, _, path in SPINE if entry == key)
            if child_doc and (configured or item["path"] != default_path or not local_source(root, item["path"]).is_file()):
                path = configured or source_rel(root, key, True)
                if local_source(root, path).is_file():
                    text = _read(root, path)
                    item["path"] = path
                    draft = re.search(r"^status:\s*draft\s*$", text, re.M)
                    body = re.sub(r"^---\n.*?\n---\s*", "", text, flags=re.S)
                    item["state"] = "draft" if draft else ("documented" if text.strip() else "template")
                    if draft and re.search(r"^user_confirmed\b", body, re.MULTILINE):
                        item["desc"] = "Есть подтверждённые сведения; документ черновой"
                    previous = modal if key == "metrics" and modal else {}
                    modal = data["modals"][key] = {**previous, "title": item["title"], "sections": [
                        {"h": _demd(heading.strip()), "body": _demd(content.strip())}
                        for heading, content in re.findall(r"^## +([^\n]+)\n(.*?)(?=^## |\Z)", body, re.M | re.S)
                        if content.strip()] + previous.get("sections", [])}
            if key == "backlog" and not plan and modal:
                modal["lead"] = "Данные плана пока не подтверждены."
            source = local_source(root, item["path"])
            found = source.is_dir() if key == "discovery" else source.is_file()
            if not found:
                item.update(state="missing", path=None)
                data["modals"][key] = {"title": item["title"], "lead": "Источник пока отсутствует."}
            elif modal:
                modal["path"] = item["path"]
        sources = sum(bool(item["path"]) for item in data["spine"])
        total = len(data["spine"])
        data["artifact_source_status"] = (f"Источники артефактов: {sources} из {total}" if sources else
                                          f"Источники артефактов не найдены (0 из {total})")
        if not (root / ".research").is_dir():
            data["discovery"] = None
    return data


def sync_snapshot(html_path: Path, data: dict) -> int:
    """Переписать встроенный в index.html снимок теми же данными, что и в data.json.

    Так страница остаётся актуальной и когда её открывают локально/статическим снимком (когда
    fetch data.json недоступен), а не только на Pages. Возвращает число заменённых блоков.
    """
    if not html_path.exists():
        return 0
    html = html_path.read_text(encoding="utf-8")
    payload = "  const SNAPSHOT = " + json.dumps(data, ensure_ascii=False, indent=2).replace("<", r"\u003c") + ";"
    new, n = re.subn(
        r"(/\* SNAPSHOT:BEGIN[^\n]*\*/\n).*?(\n\s*/\* SNAPSHOT:END \*/)",
        lambda m: m.group(1) + payload + m.group(2), html, flags=re.DOTALL)
    if n:
        html_path.write_text(new, encoding="utf-8")
    return n


def child_view(root: Path):
    path = local_source(root, ".ai/project/product-console/view.json")
    if not path.exists():
        return None
    view = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(view, dict) or set(view) - {"theme", "blocks", "sections"}:
        raise ValueError("view.json: допустимы theme, blocks и sections")
    if view.get("theme", "default") not in ("default", "mint", "amber"):
        raise ValueError("view.json: неизвестная тема")
    allowed = ("health", "metrics", "decisions", "work", "capabilities", "focus", "roadmap", "release", "artifacts")
    blocks = view.get("blocks", list(allowed))
    if (not isinstance(blocks, list) or not blocks or any(b not in allowed for b in blocks)
            or len(set(blocks)) != len(blocks)):
        raise ValueError("view.json: проверьте названия и порядок блоков")
    sections = view.get("sections", [])
    if not isinstance(sections, list) or any(
        not isinstance(row, dict) or set(row) != {"title", "text"}
        or not all(isinstance(value, str) and value.strip() for value in row.values())
        for row in sections
    ):
        raise ValueError("view.json: каждому разделу нужны title и text")
    return view


def child_sources(root: Path):
    """Optional experimental source mapping; definitions are not measurements."""
    path = local_source(root, ".ai/project/product-console/sources.json")
    if not path.exists():
        return None
    profile = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(profile, dict) or set(profile) - {"version", "github", "metrics", "catalog"}:
        raise ValueError("sources.json: допустимы version, github, metrics, catalog")
    version_source = profile.get("version")
    if version_source is not None:
        if not isinstance(version_source, dict) or set(version_source) - {"path", "key", "channel_key"} or not {"path", "key"} <= set(version_source) or any(not isinstance(v, str) or not v for v in version_source.values()):
            raise ValueError("sources.json: version требует path и key")
        values = json.loads(local_source(root, version_source["path"]).read_text(encoding="utf-8"))
        if not isinstance(values, dict) or not isinstance(values.get(version_source["key"]), str):
            raise ValueError("Источник версии не содержит объявленную строку")
        profile["version_value"] = values[version_source["key"]]
        profile["channel_value"] = values.get(version_source.get("channel_key"))
    gh = profile.get("github")
    if gh is not None:
        if not isinstance(gh, dict) or set(gh) != {"public_api", "checks", "deployment"} or gh["public_api"] is not True:
            raise ValueError("sources.json: github требует public_api=true, checks и deployment")
        names = gh["checks"]
        if not isinstance(names, list) or not 1 <= len(names) <= 32 or any(not isinstance(n, str) for n in names) or len(set(names)) != len(names):
            raise ValueError("sources.json: нужен непустой уникальный список checks")
        dep = gh["deployment"]
        if not isinstance(dep, dict) or set(dep) != {"workflow", "job"} or not isinstance(dep["job"], str) or not dep["job"].strip():
            raise ValueError("sources.json: deployment требует workflow и job")
        if any(not isinstance(n, str) or not re.fullmatch(r"[A-Za-z0-9_-]+\.ya?ml", n) for n in [*names, dep["workflow"]]):
            raise ValueError("sources.json: workflow — имя YAML-файла")
        if not local_source(root, ".github/workflows/" + dep["workflow"]).is_file():
            raise ValueError("Объявленный publisher отсутствует")
    metrics = profile.get("metrics")
    if metrics is not None:
        if not isinstance(metrics, dict) or set(metrics) != {"path", "id_column", "name_column"} or any(not isinstance(v, str) or not v for v in metrics.values()) or metrics.get("id_column") == metrics.get("name_column"):
            raise ValueError("sources.json: metrics требует path, id_column, name_column")
        rows = [[cell.strip() for cell in line.strip().strip("|").split("|")]
                for line in _read(root, metrics["path"]).splitlines() if line.lstrip().startswith("|")]
        header = next((row for row in rows if metrics["id_column"] in row and metrics["name_column"] in row), None)
        if not header:
            raise ValueError("Объявленные колонки каталога метрик отсутствуют")
        id_index, name_index = header.index(metrics["id_column"]), header.index(metrics["name_column"])
        definitions = []
        for row in rows[rows.index(header) + 1:]:
            if len(row) != len(header) or not re.fullmatch(r"[a-z][a-z0-9-]*", row[id_index]):
                continue
            if not row[name_index]:
                raise ValueError("У метрики отсутствует название")
            definitions.append({"id": row[id_index], "name": row[name_index], "value": None, "state": "unmeasured", "source": metrics["path"]})
        if not definitions or len({m["id"] for m in definitions}) != len(definitions):
            raise ValueError("Каталог метрик пуст или содержит дубликаты")
        profile["metric_definitions"] = definitions
    catalog = profile.get("catalog")
    if catalog is not None:
        fields = {"path", "items_key", "name_key", "description_key", "status_key", "group_key", "title"}
        if not isinstance(catalog, dict) or set(catalog) != fields or any(not isinstance(v, str) or not v for v in catalog.values()):
            raise ValueError("sources.json: неверная декларация каталога")
        source = json.loads(_read(root, catalog["path"]))
        items = source.get(catalog["items_key"]) if isinstance(source, dict) else None
        if not isinstance(items, list) or not items or len(items) > 5000:
            raise ValueError("Каталог не содержит объявленную коллекцию")
        groups = {}
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get(catalog["name_key"]), str):
                raise ValueError("Позиция каталога не содержит названия")
            group = str(item.get(catalog["group_key"]) or "Без группы")
            desc = str(item.get(catalog["description_key"]) or "")
            status = str(item.get(catalog["status_key"]) or "не указан")
            groups.setdefault(group, []).append({"name": item[catalog["name_key"]], "desc": desc + " · статус в описи: " + status})
        profile["catalog_modal"] = {"title": catalog["title"], "path": catalog["path"],
                                    "lead": f"Позиций в каталоге: {len(items)}. Наличие в описи не подтверждает применение в production.",
                                    "sections": [{"h": group, "list": entries} for group, entries in groups.items()]}
    return profile


def _actions_public_page(path):
    """One read of the same public Actions source using the runner's existing gh context."""
    slug = os.environ.get("GITHUB_REPOSITORY", "")
    if (os.environ.get("GITHUB_ACTIONS") != "true" or not os.environ.get("GH_TOKEN")
            or not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", slug)):
        return None
    base = "repos/" + slug
    if path != base and not path.startswith((base + "/git/ref/heads/", base + "/actions/")):
        return None
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        repo = event["repository"]
        if repo["private"] is not False or repo["full_name"] != slug:
            return None
        result = subprocess.run(["gh", "api", "--hostname", "github.com", path],
                                capture_output=True, timeout=10, check=True)
        return json.loads(result.stdout)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        # Neither stderr nor credentials belong in an exported snapshot.
        return None


def public_github(path, collection=None):
    """Public metadata only: no token in the artifact and no expanded CI rights."""
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    values = []
    for page in range(1, 11):
        suffix = (("&" if "?" in path else "?") + f"per_page=100&page={page}") if collection else ""
        request = Request("https://api.github.com/" + path + suffix,
                          headers={"Accept": "application/vnd.github+json", "User-Agent": "AI-Ops-Product-Console"})
        try:
            with urlopen(request, timeout=10) as response:
                data = json.load(response)
        except HTTPError as exc:
            if exc.code not in (403, 429) or (exc.headers or {}).get("X-RateLimit-Remaining") != "0":
                raise
            data = _actions_public_page(path + suffix)
            if data is None:
                raise
        if not collection:
            return data
        batch = data if collection == "list" else data[collection]
        if not isinstance(batch, list):
            raise ValueError("GitHub вернул неверную коллекцию")
        values.extend(batch)
        if collection != "list":
            count = data.get("total_count")
            if type(count) is not int or count < len(values):
                raise ValueError("GitHub вернул неверное число записей")
            if len(values) == count:
                return values
        elif len(batch) < 100:
            return values
        if not batch:
            raise ValueError("Коллекция GitHub неполна")
    raise ValueError("Коллекция GitHub превышает лимит пульта")


def source_evidence(repo, profile, api=public_github):
    """Read main, exact-SHA CI and the declared deployment independently."""
    from urllib.parse import quote
    slug = repo["owner"] + "/" + repo["name"]
    base = "repos/" + slug
    gh = profile["github"]
    unknown = lambda label, error: {"state": "unknown", "label": label, "detail": str(error)}
    result = {"tech": unknown("Проверки GitHub недоступны", "Источник ещё не прочитан"),
              "deploy": unknown("Данные публикации недоступны", "Источник ещё не прочитан"), "release": None,
              "issues": None, "observed_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
    try:
        metadata = api(base)
        if metadata.get("private") is not False or metadata.get("full_name", "").lower() != slug.lower():
            raise ValueError("Публичный GitHub API не подтвердил репозиторий")
        branch = metadata["default_branch"]
        head = api(base + "/git/ref/heads/" + quote(branch, safe=""))["object"]["sha"]
        if not re.fullmatch(r"[a-f0-9]{40}", head):
            raise ValueError("GitHub не подтвердил SHA main")
        result.update(main_sha=head, default_branch=branch)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result["tech"]["detail"] = result["deploy"]["detail"] = str(exc)
        return result
    valid = lambda r: r.get("head_branch") == branch and r.get("repository", {}).get("full_name", "").lower() == slug.lower()
    try:
        runs = api(base + f"/actions/runs?head_sha={head}&event=push", "workflow_runs")
        latest = {}
        for run in runs:
            if not valid(run) or run.get("head_sha") != head or run.get("event") != "push":
                continue
            name = run.get("path", "").removeprefix(".github/workflows/")
            if name in gh["checks"] and (name not in latest or (run["id"], run.get("run_attempt", 1)) > (latest[name]["id"], latest[name].get("run_attempt", 1))):
                latest[name] = run
        checked = {}
        failed_jobs = False
        for name, run in latest.items():
            if run.get("status") != "completed" or run.get("conclusion") != "success":
                checked[name] = False
                continue
            attempt = run.get("run_attempt", 1)
            jobs = api(base + f"/actions/runs/{run['id']}/attempts/{attempt}/jobs", "jobs")
            bound = bool(jobs) and all(j.get("run_id") == run["id"] and j.get("head_sha") == head and j.get("run_attempt") == attempt for j in jobs)
            checked[name] = bound and all(j.get("status") == "completed" and j.get("conclusion") == "success" for j in jobs)
            failed_jobs = failed_jobs or (bound and any(j.get("status") == "completed" and j.get("conclusion") in {"failure", "timed_out"} for j in jobs))
        passed = sum(checked.values())
        failed = failed_jobs or any(r.get("status") == "completed" and r.get("conclusion") in {"failure", "timed_out"} for r in latest.values())
        state = "red" if failed else ("green" if passed == len(gh["checks"]) else "yellow")
        result["tech"] = {"state": state, "head": head, "passed": passed, "total": len(gh["checks"]),
                          "label": f"Проверки {head[:7]} · {passed}/{len(gh['checks'])}",
                          "detail": f"Проверки main {head}: {passed}/{len(gh['checks'])} завершены успешно.",
                          "sources": [{"name": name, "url": r["html_url"], "attempt": r.get("run_attempt", 1)} for name, r in latest.items()]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result["tech"] = unknown("Проверки GitHub недоступны", exc)
    try:
        dep = gh["deployment"]
        runs = api(base + "/actions/workflows/" + dep["workflow"] + "/runs?branch=" + quote(branch, safe=""), "workflow_runs")
        runs = sorted((r for r in runs if valid(r) and r.get("path") == ".github/workflows/" + dep["workflow"]), key=lambda r: (r["id"], r.get("run_attempt", 1)), reverse=True)
        if not runs:
            raise ValueError("Нет запусков объявленного publisher")
        last = runs[0]
        live = None
        for candidate in runs:
            if candidate.get("status") != "completed" or candidate.get("conclusion") != "success":
                continue
            jobs = api(base + f"/actions/runs/{candidate['id']}/attempts/{candidate.get('run_attempt', 1)}/jobs", "jobs")
            matches = [j for j in jobs if j.get("name") == dep["job"] and j.get("run_id") == candidate["id"] and j.get("head_sha") == candidate["head_sha"] and j.get("run_attempt") == candidate.get("run_attempt", 1)]
            if len(matches) == 1 and matches[0].get("status") == "completed" and matches[0].get("conclusion") == "success":
                live = candidate
                break
        pending = last.get("status") != "completed"
        failed = last.get("status") == "completed" and last.get("conclusion") in {"failure", "timed_out"}
        state = "red" if failed else ("yellow" if pending or not live or live["head_sha"] != head else "green")
        label = ("Публикация завершается" if pending else "Публикация не прошла" if failed else "Опубликовано: " + live["head_sha"][:7] if live else "Публикация не подтверждена")
        if live and not pending and not failed and live["head_sha"] != head:
            label = "Опубликовано " + live["head_sha"][:7] + "; main новее"
        result["deploy"] = {"state": state, "label": label, "sha": live["head_sha"] if live else None,
                            "url": (live or last)["html_url"], "detail": "Источник: " + dep["workflow"] + ", job " + dep["job"] + ". GitHub Release — отдельный факт.", "pending": pending}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result["deploy"] = unknown("Данные Pages недоступны", exc)
    try:
        issues = api(base + "/issues?state=open", "list")
        result["issues"] = [{"id": i["number"], "title": i["title"], "kind": "task", "kind_ru": "задача", "updated": i["updated_at"][:10]} for i in issues if "pull_request" not in i]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result["issues_error"] = str(exc)
    return result


def attach_overview(root: Path, data: dict) -> None:
    """Custom block orders keep their original layout."""
    if (data.get("view") or {}).get("blocks"):
        return
    from dashboard.brief import build_brief, coverage_history
    from dashboard.catalog import build_catalog

    brief = build_brief(root, data)
    data["brief"] = {"schema": 1, **brief, **build_catalog(root, data), **coverage_history(root, data, brief)}


def render_child_page(root: Path, page: Path):
    view = child_view(root)
    data = build(root, standalone=True)
    if view:
        data["view"] = view
        if view.get("sections"):
            data["modals"]["project-sections"] = {"title": "Разделы проекта", "sections": [
                {"h": row["title"], "body": row["text"]} for row in view["sections"]]}
    profile = child_sources(root)
    if profile:
        if "version_value" in profile:
            data["version"], data["channel"] = profile["version_value"], profile.get("channel_value")
        if "metric_definitions" in profile:
            data["product_metric_definitions"] = profile["metric_definitions"]
            for item in data["spine"]:
                if item["key"] == "metrics":
                    item["desc"] = f"Определено метрик: {len(profile['metric_definitions'])}; измерений нет"
        if "catalog_modal" in profile:
            catalog = profile["catalog"]
            for item in data["spine"]:
                if item["key"] == "capability":
                    item.update(title=catalog["title"], path=catalog["path"], state="catalog", desc="Состав по описи; использование не измерено")
            data["modals"]["capability"] = profile["catalog_modal"]
            count = sum(bool(item["path"]) for item in data["spine"])
            data["artifact_source_status"] = f"Источники артефактов: {count} из {len(data['spine'])}"
        if profile.get("github") and data.get("repo"):
            evidence = source_evidence(data["repo"], profile)
            data["issues"] = evidence.pop("issues")
            data["metrics"]["delivery_evidence"] = evidence
            data["github_sources"] = profile["github"]
            data["github_observed_at"] = evidence["observed_at"]
            data["github_refresh_error"] = next((evidence[k]["detail"] for k in ("tech", "deploy") if evidence[k]["state"] == "unknown"), evidence.get("issues_error"))
            data["github_issues_error"] = evidence.get("issues_error")
    attach_overview(root, data)
    template = Path(__file__).with_name("index.html").read_bytes()
    # Single-file child consoles use the system fallbacks from the shared CSS.
    page.write_bytes(re.sub(rb"^<link data-hosted-font [^>]*>\r?\n", b"", template, flags=re.MULTILINE))
    if sync_snapshot(page, data) != 1:
        raise ValueError("Шаблон пульта повреждён")
    print(data["artifact_source_status"], file=sys.stderr)


def answer_offer(root: Path, answer: str) -> int:
    from ai_ops_kit.planning.first_hour import CONSOLE_DECISION, existing_console
    decision = local_source(root, CONSOLE_DECISION)
    if decision.is_symlink():
        raise ValueError("Файл решения является ссылкой")
    existing = existing_console(root)
    if answer == "yes" and not existing:
        child_console(root, None)
    decision.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=decision.parent) as tmp:
        value = Path(tmp) / "choice"
        value.write_text(answer + "\n", encoding="utf-8")
        os.replace(value, decision)
    if answer == "no":
        print("Выбор сохранён. Предложение создания пульта отключено.")
    elif existing:
        print(f"Пульт уже есть: {existing}")
    return 0


CONSOLE_MARKER = b"<!-- ai-ops product-console sha256="


def generated_console(raw: bytes) -> bool:
    content, _, footer = raw.rpartition(CONSOLE_MARKER)
    return bool(content) and footer == hashlib.sha256(content).hexdigest().encode() + b" -->\n"


def pages_artifact(root: Path, destination: Path) -> int:
    source = root / "product-console.html"
    if source.is_symlink() or not source.is_file() or not generated_console(source.read_bytes()):
        raise ValueError("Сначала создайте или подтвердите миграцию локального пульта")
    destination.mkdir(exist_ok=False)
    page = destination / "index.html"
    try:
        render_child_page(root, page)
    except Exception:
        page.unlink(missing_ok=True)
        destination.rmdir()
        raise
    print(page)
    return 0


def enable_refresh(root: Path, mode: str) -> int:
    """Prepare a reviewed, opt-in workflow. Never change deployment settings."""
    if mode not in ("shared", "server"):
        raise ValueError("Неизвестный способ публикации")
    if (child_view(root) or {}).get("blocks"):
        raise ValueError("Автообновление требует стандартного порядка блоков без view.json.blocks")
    workflows = local_source(root, ".github/workflows")
    target = workflows / "product-console.yml"
    template = Path(__file__).resolve().parents[1] / f"templates/ci/product-console-{mode}.yml"
    if any((workflows / name).exists() for name in ("ai-ops-product-console-pages.yml", "product-console.yaml")):
        raise ValueError("В проекте уже есть издатель пульта")
    if mode == "shared":
        site = local_source(root, ".github/workflows/pages.yml")
        page = local_source(root, "product-console.html")
        if not site.is_file() or "deploy-pages@" not in site.read_text(encoding="utf-8"):
            raise ValueError("Нужен существующий издатель pages.yml")
        if not page.is_file() or not generated_console(page.read_bytes()):
            raise ValueError("Сначала создайте штатный product-console.html")
    content = template.read_bytes()
    if target.is_symlink() or (target.exists() and target.read_bytes() != content):
        raise ValueError("Существующий workflow изменён владельцем")
    workflows.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(content)
    variable = "AI_OPS_CONSOLE_PAGES=shared" if mode == "shared" else "AI_OPS_CONSOLE_SERVER=owner/repo"
    print(f"Файл для PR подготовлен. После проверки условий в ai-run задайте {variable}.")
    return 0


def enable_pages(root: Path) -> int:
    workflows = local_source(root, ".github/workflows")
    target = workflows / "ai-ops-product-console-pages.yml"
    template = Path(__file__).resolve().parents[1] / "templates/ci/product-console-pages.yml"
    for path in workflows.glob("*"):
        if path == target or path.suffix.lower() not in {".yaml", ".yml"}:
            continue
        contents = local_source(root, str(path.relative_to(root))).read_text(encoding="utf-8")
        if re.search(r"deploy-pages@|upload-pages-artifact@|pages:\s*write|gh-pages", contents, re.I):
            raise ValueError("В проекте уже есть издатель Pages. Обновляйте снимок отдельно от обязательных проверок и выпуска продукта (см. ai-run).")
    workflows.mkdir(parents=True, exist_ok=True)
    content = template.read_bytes()
    if target.is_symlink():
        raise ValueError("Путь издателя является ссылкой")
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(content)
    else:
        previous = target.read_bytes()
        if previous != content:
            # Only exact, unmodified stock publishers can be upgraded.
            if hashlib.sha256(previous).hexdigest() not in {
                "4fa208ade604a870a9c8d971c62be92c948e5cd8f022f59159c2d27d661b4dbb",
                "9839ff89c6830cb74634d5d7bb402353c46accd7397a305ac6054478ff4f7894",
            }:
                raise ValueError("Существующий workflow изменён владельцем")
            with tempfile.TemporaryDirectory(dir=workflows) as tmp:
                replacement = Path(tmp) / target.name
                replacement.write_bytes(content)
                shutil.copymode(target, replacement)
                if target.is_symlink() or target.read_bytes() != previous:
                    raise ValueError("Workflow изменился во время подготовки")
                os.replace(replacement, target)
    print("Workflow подготовлен. Для отдельного сайта пульта выберите GitHub Actions в Settings → Pages "
          "и задайте переменную репозитория AI_OPS_CONSOLE_PAGES=dedicated.")
    return 0


def child_console(root: Path, migrate: str | None) -> int:
    target = root / "product-console.html"
    if target.is_symlink():
        raise ValueError("Путь пульта является символической ссылкой")
    previous = target.read_bytes() if target.exists() else None
    backup = None
    if previous is not None:
        digest = hashlib.sha256(previous).hexdigest()
        if not generated_console(previous):
            if migrate != digest:
                raise ValueError(f"Обнаружен существующий пульт. Для замены с резервной копией: --migrate {digest}")
            backup = target.with_name(f".product-console-{digest}.bak")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        page = Path(tmp) / "index.html"
        render_child_page(root, page)
        content = page.read_bytes()
        with page.open("ab") as out:
            out.write(CONSOLE_MARKER + hashlib.sha256(content).hexdigest().encode() + b" -->\n")
        if target.is_symlink() or (target.read_bytes() if target.exists() else None) != previous:
            raise ValueError("Пульт изменился во время сборки")
        if backup is not None:
            try:
                with backup.open("xb") as out:
                    out.write(previous)
            except FileExistsError:
                if backup.is_symlink() or backup.read_bytes() != previous:
                    raise ValueError("Конфликт резервной копии") from None
        if previous is None:
            os.link(page, target)
        else:
            os.replace(page, target)
    print(target)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Собрать data.json для продуктового пульта AI Ops Kit")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--next-action-json", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--out", default=None)
    ap.add_argument("--release-summary", action="store_true", help="результат после подтверждённого deploy")
    ap.add_argument("--release-plan", action="store_true", help="полная read-only сверка выпуска")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--answer", choices=("yes", "no"), help="ответ на предложение создать пульт")
    mode.add_argument("--pages-output", type=Path, help="создать новый каталог только с готовой страницей")
    mode.add_argument("--enable-refresh", choices=("shared", "server"), help="подготовить обновление пульта на работающем сайте")
    mode.add_argument("--enable-pages", action="store_true", help="подготовить отдельный workflow публикации")
    mode.add_argument("--child", action="store_true", help="построить автономный пульт текущего проекта")
    ap.add_argument("--migrate", metavar="SHA256", help="сохранить исходный пульт перед заменой")
    args = ap.parse_args()
    root = Path(args.repo).resolve()
    if args.next_action_json:
        from ai_ops_kit.planning import delivery_plan, next_work
        print(json.dumps({"source": delivery_plan.plan_rel(root), "report": next_work.compute(root)}))
        return 0
    if args.answer or args.enable_pages or args.enable_refresh or args.pages_output:
        if args.migrate or args.out or args.release_summary or args.release_plan:
            ap.error("Параметры разных режимов несовместимы")
        try:
            if args.answer:
                return answer_offer(root, args.answer)
            if args.enable_refresh:
                return enable_refresh(root, args.enable_refresh)
            if args.enable_pages:
                return enable_pages(root)
            return pages_artifact(root, args.pages_output)
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.child:
        if args.out or args.release_summary or args.release_plan:
            ap.error("--child создаёт локальный product-console.html")
        try:
            return child_console(root, args.migrate)
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.migrate:
        ap.error("--migrate применяется с --child")
    if args.release_summary:
        from ai_ops_kit.devtools.release_plan_sources import emit_summary
        return emit_summary(root)
    if not (root / "VERSION").exists():
        print(f"[build_data] не репозиторий кита: нет VERSION в {root}", file=sys.stderr)
        return 1
    out = Path(args.out) if args.out else Path(__file__).resolve().parent / "data.json"
    release = None
    if args.release_plan:
        from ai_ops_kit.devtools.release_plan_sources import refresh
        release = refresh(root)
    data = build(root, release_plan=release)
    attach_overview(root, data)
    from dashboard.public_snapshot import project, save_owner_snapshot
    private = save_owner_snapshot(root, data)
    template = Path(__file__).resolve().parent / "index.html"
    private_page = private.with_suffix(".local.html")
    if private_page.is_symlink():
        raise ValueError("private dashboard page is not a regular file")
    with os.fdopen(os.open(private_page, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as stream:
        stream.write(template.read_bytes())
    os.chmod(private_page, 0o600)
    sync_snapshot(private_page, data)
    data = project(data)
    from ai_ops_kit.shared.lifecycle_store import durable_write_json
    saved = durable_write_json(out, data, require_keys=("generated_at", "repo", "release_plan"))
    if not saved["ok"]:
        print("[build_data] запись показателей не подтверждена", file=sys.stderr)
        return 1
    # Держать встроенный снимок в index.html в синхроне с data.json (актуальность вне Pages).
    synced = sync_snapshot(Path(__file__).resolve().parent / "index.html", data)
    g = data["goals"]
    print(f"[build_data] записано: {out}")
    print(f"[build_data] версия {data['version']} · целей {g['total']} "
          f"(достигнуто {g['achieved']}, в работе {g['active']}) · "
          f"задач {data['public_metrics']['open_issues'] if data['public_metrics']['open_issues'] is not None else '—'}")
    print(f"[build_data] встроенный снимок index.html: "
          f"{'обновлён' if synced else 'маркеры не найдены — пропущено'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

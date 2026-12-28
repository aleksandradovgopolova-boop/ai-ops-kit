"""Обзор из уже собранного снимка. Без чтения файлов проекта и сетевых запросов."""

from datetime import datetime
import re


def _obj(value):
    return value if isinstance(value, dict) else {}


def _rows(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _text(value):
    if not isinstance(value, str) or re.search(r"[<>@]|://|[\x00-\x08]", value):
        return ""
    return " ".join(value.split())


def _first(rows, key):
    return next((s for row in rows if (s := _text(row.get(key)))), "")


def _metrics(data):
    metrics = _obj(data.get("metrics"))
    modal = _obj(_obj(data.get("modals")).get("metrics"))
    obs = _obj(metrics.get("observations"))
    agg = _obj(obs.get("aggregate"))
    coverage = _obj(data.get("outcome_coverage"))
    num, den = coverage.get("numerator"), coverage.get("denominator")
    lead = _text(modal.get("lead"))
    rows = []
    if type(num) is int and type(den) is int and 0 <= num <= den and den:
        rows.append(["Функции с замером эффекта", f"{num} из {den}",
                     lead or "Доля функций с подтверждённым путём от идеи до замера."])
    elif lead:
        rows.append(["Главная метрика", "Нет замера", lead])
    median = _text(agg.get("median_intent_to_verified"))
    if median:
        median = re.sub(r"^(\d+)m(\d+)s$", r"\1 мин \2 с", median)
        rows.append(["До проверки изменения, медиана", median, "От постановки до проверенного изменения."])
    rate = _text(agg.get("verified_pr_rate"))
    if rate:
        rows.append(["Задачи с проверкой", rate, "Проверенные изменения без ручной доводки."])
    for section in _rows(modal.get("sections")):
        if len(rows) >= 3:
            break
        heading = _text(section.get("h")).lower()
        if heading == "утверждённые метрики":
            body = section.get("body")
            for title in re.findall(r"^\d+[.)]\s+([^\n]+)", body if isinstance(body, str) else "", re.M):
                if _text(title):
                    rows.append([_text(title).rstrip("."), "Нет замера", "Показатель определён в документе метрик."])
        elif heading in ("outcome metrics", "показатели продукта"):
            for item in _rows(section.get("list")):
                if _text(item.get("name")):
                    rows.append([_text(item["name"]), "Нет замера", _text(item.get("desc"))])
    definitions = _rows(data.get("product_metric_definitions"))
    if definitions:
        rows = [[_text(m.get("name")), "Нет замера", "Показатель из каталога."]
                for m in definitions if _text(m.get("name"))]
    if not rows:
        rows.append(["Продуктовые показатели", "Нет данных", "Нужен источник измерений."])
    return {"metrics": rows if definitions else rows[:3], "period": "Ключевые метрики",
            "connectedUsers": {"count": None, "note": "Число пользователей с рабочим доступом неизвестно."},
            "reason": _text(obs.get("honest_note")) or _text(modal.get("note")) or "Замеры использования недоступны.",
            "measure": lead or "Метрики продукта", "method": lead or "Методика не указана."}


def _engineering(data, delivery, basis, stamp):
    tech = _obj(delivery.get("tech"))
    repo = _obj(data.get("repo"))
    slug = f"{_text(repo.get('owner'))}/{_text(repo.get('name'))}"
    links = []
    if re.fullmatch(r"[\w.-]+/[\w.-]+", slug):
        prefix = f"https://github.com/{slug}/actions/runs/"
        for source in _rows(tech.get("sources")):
            url = source.get("url")
            if isinstance(url, str) and re.fullmatch(re.escape(prefix) + r"[0-9]+", url):
                links.append([_text(source.get("name")) or "Проверка", url])
    dims = _rows(_obj(data.get("metrics")).get("tech_dimensions"))
    architecture = next((item for item in dims if item.get("key") == "architecture"), {})
    head = tech.get("head") or delivery.get("main_sha")
    if head and basis and basis != head:
        tech, links = {"detail": "Результаты относятся к другой ревизии."}, []
    rows = []
    for title, item, refs, limit in [
        ("Архитектура", architecture, [], "Статическая проверка охватывает только описанные правила."),
        ("Код", tech, links, "Автоматические проверки не подтверждают приёмку продукта."),
        ("Процесс", _obj(delivery.get("deploy")), [], "Публикация версии и обновление среды проверяются отдельно."),
    ]:
        state = {"green": "known", "red": "issue"}.get(_text(item.get("state")), "caution")
        detail = _text(item.get("detail")) or "Подробности недоступны."
        summary = _text(item.get("label")) or _text(item.get("detail")) or "Нет данных"
        if summary == title:
            summary = {"green": "Правила соблюдены", "red": "Есть нарушения"}.get(_text(item.get("state")), detail)
        rows.append([title, state, summary, detail, stamp, "Результат проверки", detail,
                     "Ограничение", limit, "Сверить с источником проверки.", refs])
    return {"eng": rows, "overall": rows[1][2]}


def _delivery(data):
    delivery = _obj(_obj(data.get("metrics")).get("delivery_evidence"))
    revision = _first(_rows(data.get("recent_changes")), "sha") or _text(delivery.get("main_sha"))
    blob = _obj(data.get("repo")).get("blob_base")
    if isinstance(blob, str) and re.fullmatch("[a-f0-9]{40}", blob.split("/")[-1]):
        revision = blob.split("/")[-1]
    basis = revision if re.fullmatch("[a-f0-9]{40}", revision) else ""
    checked = _text(data.get("generated_at"))
    try:
        dt = datetime.fromisoformat(checked.replace("Z", "+00:00"))
        stamp = dt.strftime("Срез %d.%m · %H:%M %z").strip()
    except ValueError:
        checked, stamp = "", "Дата среза неизвестна"
    version = _text(data.get("version"))
    published = _obj(delivery.get("release"))
    tag = _text(published.get("tag"))
    date = _text(published.get("published_at"))
    release = f"Опубликована {tag}" if tag and date else "Публикация не подтверждена"
    deploy = _obj(delivery.get("deploy"))
    stage = _text(data.get("channel"))
    evidence = []
    for item in _rows(data.get("spine")):
        path = _text(item.get("path"))
        if (item.get("state") != "missing" and re.fullmatch(r"[\w.\-]+(?:/[\w.\-]+)*", path)
                and not {".", ".."}.intersection(path.split("/")) and _text(item.get("title"))):
            evidence.append([_text(item["title"]), path])
    return {"stage": {"candidate": "Кандидат в выпуск", "qualification": "Квалификация",
                      "stable": "Стабильная версия", "pilot": "Пилот"}.get(stage, stage or "Этап не указан"),
            "version": version, "basis": basis or "нет данных", "checked": checked, "stamp": stamp,
            "release": _text(deploy.get("label")) or release, "evidence": evidence,
            "change": _text(deploy.get("detail")) or release,
            "ship": [["В коде", version or "Версия неизвестна", basis],
                     ["Выпуск", release, date], ["Обновление среды", _text(deploy.get("label")) or
                      "Нет подтверждения", _text(deploy.get("detail"))]],
            **_engineering(data, delivery, basis, stamp)}


def _decision(data):
    decisions = _obj(data.get("decisions"))
    # Keep source indices so details never repeat the question already shown.
    withdrawn = re.compile(r"снято ожидание|снял[аи]? ожидание|больше не жд[её]м", re.I)
    groups = {}
    for key in ("owner", "team"):
        entries = decisions.get(key)
        groups[key] = [(i, r) for i, r in enumerate(entries if isinstance(entries, list) else [])
                       if isinstance(r, dict) and not withdrawn.search(_text(r.get("detail")))]
    owner, team = (groups[k] for k in ("owner", "team"))
    choices = owner or team
    first = choices[0][1] if choices else {}
    remaining = {key: [i for i, _ in items[1 if items is choices else 0:]] for key, items in groups.items()}
    empty = ("Открытых вопросов нет" if all(isinstance(decisions.get(k), list) for k in ("owner", "team"))
             else "Вопросы недоступны")
    title, detail = _text(first.get("title")), _text(first.get("detail"))
    question = title if title.endswith("?") else detail or title or empty
    if question == detail:
        detail = title
    summary, _, constraint = question.partition(";")
    if len(summary) > 84:
        summary = summary[:83].rsplit(" ", 1)[0] + "…"
    note = constraint.strip() or detail
    if len(note) > 78:
        note = note[:77].rsplit(" ", 1)[0] + "…"
    return {"ask": summary, "question": question, "context": detail, "why": note,
            "audience": "Решение владельца" if owner else ("Решение команды продукта" if team else "Решения"),
            "remaining": remaining,
            "owner": (_text(owner[0][1].get("detail")) or _text(owner[0][1].get("title"))) if owner else "",
            "team": (_text(team[0][1].get("detail")) or _text(team[0][1].get("title"))) if team else ""}


def _criterion(row, index):
    label = _text(row.get("label")) or _text(row.get("key"))
    if not label or re.fullmatch(r"[a-z0-9]+(?:[_-][a-z0-9]+)+", label):
        return f"Критерий {index}"
    return label


def build_brief(root, data):
    """Используем только публичные поля текущего снимка. root оставлен для контракта сборщика."""
    data = _obj(data)
    focus = _obj(data.get("current_focus"))
    outcomes = _rows(focus.get("outcomes"))
    criteria = [(_criterion(x, i), x.get("done")) for i, x in enumerate(outcomes, 1)]
    gap = next((s for s, done in criteria if s and done is False), "")
    win = next((s for s, done in criteria if s and done is True), "")
    if win.startswith("Критерий "):
        win = f"Подтверждено критериев цели · {sum(done is True for _, done in criteria)} из {len(criteria)}"
    titles = _obj(_obj(data.get("goals")).get("titles"))
    road = []
    for key in ("now", "next", "later"):
        items = next((r.get("items") for r in _rows(data.get("roadmap")) if r.get("key") == key), [])
        road.append((_text(items[0]) if isinstance(items, list) and items else "") or "Не указано")
    goal = _text(focus.get("title")) or _text(titles.get(_text(focus.get("id")))) or "Текущая цель не указана"
    action = _obj(data.get("next_action"))
    report = _obj(action.get("report")) if action.get("state") == "known" else {}
    if gap:
        gap = f"Осталось подтвердить «{gap}»"
    step = _text(_obj(report.get("next_best")).get("title")) or gap or "Следующий шаг не определён"
    tasks = _rows(data.get("work_now"))
    active = _first(tasks, "title")
    work = active or ("Следующий шаг. " + step if report.get("next_best") else step)
    blocker = _first([x for x in tasks if x.get("status") == "blocked"], "blocked_by")
    delivery = _delivery(data)
    failed = delivery["eng"][1][1] == "issue"
    risk = blocker or ("Есть ошибки в проверках" if failed else ("Открытый критерий цели" if gap else "Риск не указан"))
    note = blocker or (delivery["overall"] if failed else gap)
    field = _obj(_obj(data.get("metrics")).get("field_readout"))
    people, repos = field.get("people"), field.get("repositories")
    if type(people) is int and type(repos) is int and people > 0 and repos > 0:
        win = win or f"Приняты работы в проектах · {repos}. Участников · {people}"
    result = win or ("Пока нет подтверждённых критериев" if gap else "Выполненные критерии не указаны")
    return {"name": _text(data.get("product_name")) or "Продукт",
            "about": _text(data.get("product_description")) or _text(_obj(data.get("product_tagline")).get("tagline")),
            "focus": goal, "gap": gap, "road": road, "outcomes": [s for s, _ in criteria],
            "headline": goal, "status": risk, "riskLabel": "Риск", "risk": risk, "riskNote": note,
            "work": work, "nowShort": work, "step": step, "check": step, "win": result,
            "wonShort": result, "done": result, "result": result,
            **_decision(data), **_metrics(data), **delivery}


def coverage_history(root, data, brief):
    """A zero is provable on past dates only when every passport is unchanged
    and there is no outcome readout. Never project a current success backwards.
    """
    import subprocess

    coverage = _obj(data.get("outcome_coverage"))
    denominator = coverage.get("denominator")
    if (data.get("standalone") or type(denominator) is not int or denominator < 1
            or coverage.get("numerator") != 0 or not re.fullmatch("[0-9a-f]{40}", brief["basis"])):
        return {}

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True, timeout=3,
                                       stderr=subprocess.DEVNULL).strip()

    try:
        head = brief["basis"]
        tree = git("rev-parse", head + ":features")
        paths = git("ls-tree", "-r", "--name-only", tree).splitlines()
        if (sum(p.endswith("/blueprint.yaml") for p in paths) != denominator
                or any(p.endswith("/outcome-readout.yaml") for p in paths)):
            return {}
        days = {}
        for line in git("log", "--first-parent", "-250", "--format=%cs %H", head).splitlines():
            day, sha = line.split()
            if day in days:
                continue
            if git("rev-parse", sha + ":features") != tree:
                break
            days[day] = sha
            if len(days) == 7:
                break
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    if len(days) < 2:
        return {}
    points = [[day, sha, 0] for day, sha in sorted(days.items())]
    labels = [".".join(row[0].split("-")[2:0:-1]) for row in points]
    return {"trend": {"path": "features", "points": points, "range": labels[0] + " – " + labels[-1],
                      "title": "Функции с замером эффекта", "suffix": "", "aux": "Функции с паспортом",
                      "value": str(denominator), "good": f"Есть паспорта функций · {denominator}",
                      "alert": "Нет подтверждённых замеров эффекта",
                      "note": "Сравниваются версии с одинаковыми паспортами и без отчётов о результате."}}

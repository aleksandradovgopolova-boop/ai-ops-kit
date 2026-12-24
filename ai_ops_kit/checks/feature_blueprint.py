"""Проверяющая логика feature-blueprint, вынесена из `validation/validate_feature_blueprint.py`
вниз (лента №5), чтобы рантайм (lifecycle.run_report) звал её ВНИЗ, без восходящего ребра
lifecycle -> validation.

Валидатор feature-blueprint читает КАТАЛОГ функции (blueprint.yaml, существование артефактов,
DeliveryReceipt, долг доказательства) — это read-only I/O, и разложить его на «чистое check(data) +
I/O у вызывателя» нельзя, не переписав обход. Поэтому логика переезжает сюда целиком: `checks`
держит проверяющую логику НИЖЕ entrypoints, зависит только от stdlib и pyyaml и НЕ импортирует
ничего из ai_ops_kit выше foundation. CLI-обёртка в `validation` ре-экспортирует эти имена.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from ai_ops_kit.checks import cross_artifacts as vca
from ai_ops_kit.shared.work_areas import artifact_sha, load_generation


STAGES = ["discovery", "definition", "ux", "architecture", "delivery",
          "analytics", "documentation", "release", "monitoring", "adoption", "retrospective"]
STATUSES = {"planned", "draft", "done", "declined"}
FEATURE_STATUSES = {"planned", "in-progress", "released", "retired"}
# Профили (v2.3): скоуп стадий объявляется явно в feature.profile — это не молчаливый пропуск.
PROFILES = {
    "full": STAGES,
    "lean": ["discovery", "definition", "delivery", "analytics", "retrospective"],
}



# ── Долг доказательства поставки ──────────────────────────────────────────────────────────────
# Правило «`released` требует SHA-verified DeliveryReceipt» появилось в 3.27.4. У репозиториев,
# выпускавших функции ДО этого, доказательства нет и восстановить его нечем: `sha_verified` ставится
# только сверкой записанного DeliveryIntent с remote, а интента тогда не записывали. Подделать флаг
# нельзя — это переопределение проверенного факта, ровно то, что кит запрещает.
#
# Поэтому отсутствие доказательства признаётся ОТДЕЛЬНЫМ состоянием: `.ai/project/
# delivery-proof-debt.yaml` говорит «доказательства нет», а не «доказательство есть». Для функций из
# этого списка находка перестаёт валить прогон, но НЕ исчезает: она остаётся долгом с числом и в
# `doctor`, и в выводе валидатора. «Не знаю» не превращается в «в порядке» — оно перестаёт
# блокировать то, что закрыть нечем.
DEBT_REL = ".ai/project/delivery-proof-debt.yaml"


def _debt_ids(feature_dir: Path) -> set:
    """id функций, за которыми признан долг доказательства. -> множество.

    Учитывается только запись с `status_at_record: released`: иначе дописанная руками строка
    про запланированную функцию давала бы обход правила, а не признание истории.
    """
    root = feature_dir.parent.parent            # features/<id>/ -> корень репозитория
    p = root / DEBT_REL
    if not p.is_file():
        return set()
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return set()                            # нечитаемый файл — не оправдание, правило в силе
    if data.get("kind") != "DeliveryProofDebt":
        return set()
    return {str(f.get("id")) for f in (data.get("features") or [])
            if isinstance(f, dict) and f.get("status_at_record") == "released"}


def validate_dir_full(feature_dir: Path):
    errors, advisories = [], []

    def fail(msg):
        errors.append(f"{feature_dir.name}: {msg}")

    def debt(msg):
        """Находка, которую закрыть нечем: остаётся видимой, но не валит прогон."""
        advisories.append(f"{feature_dir.name}: {msg}")

    bp_path = feature_dir / "blueprint.yaml"
    if not bp_path.exists():
        fail("нет blueprint.yaml")
        return errors, advisories
    try:
        bp = yaml.safe_load(bp_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        fail(f"невалидный YAML: {exc}")
        return errors, advisories
    if not isinstance(bp, dict):
        fail("верхний уровень не словарь")
        return errors, advisories
    if bp.get("kind") != "feature-blueprint":
        fail(f"kind '{bp.get('kind')}' != feature-blueprint")
    if bp.get("schema_version") != 1:
        fail(f"schema_version '{bp.get('schema_version')}' != 1")

    feature = bp.get("feature")
    if not isinstance(feature, dict):
        fail("нет секции feature")
        return errors, advisories
    for f in ("id", "name", "status", "current_stage"):
        if not feature.get(f):
            fail(f"feature без поля '{f}'")
    if feature.get("status") and feature["status"] not in FEATURE_STATUSES:
        fail(f"feature.status '{feature['status']}' вне {sorted(FEATURE_STATUSES)}")
    profile = feature.get("profile", "full")
    if profile not in PROFILES:
        fail(f"feature.profile '{profile}' вне {sorted(PROFILES)}")
        return errors, advisories
    stage = feature.get("current_stage")
    if stage not in STAGES:
        fail(f"current_stage '{stage}' вне словаря стадий")
        return errors, advisories
    if profile == "lean" and stage not in PROFILES["lean"]:
        fail(f"current_stage '{stage}' вне lean-профиля {PROFILES['lean']}")
        return errors, advisories
    reached = set(STAGES[:STAGES.index(stage) + 1])
    reached_required = reached & set(PROFILES[profile])

    artifacts = bp.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        fail("нет непустого artifacts")
        return errors, advisories

    for st, entries in artifacts.items():
        if st not in STAGES:
            fail(f"artifacts: стадия '{st}' вне словаря стадий")
            continue
        if not isinstance(entries, list):
            fail(f"artifacts.{st}: не список")
            continue
        for e in entries:
            if not isinstance(e, dict) or not e.get("path"):
                fail(f"artifacts.{st}: запись без path")
                continue
            status = e.get("status", "planned")
            if status not in STATUSES:
                fail(f"artifacts.{st}.{e['path']}: status '{status}' вне {sorted(STATUSES)}")
            if status == "declined" and not e.get("declined_reason"):
                fail(f"artifacts.{st}.{e['path']}: declined без declined_reason")
            if st in reached and status != "declined":
                if not (feature_dir / e["path"]).exists():
                    fail(f"artifacts.{st}: файл '{e['path']}' не существует, "
                         f"а стадия '{st}' уже достигнута (либо пометьте declined с причиной)")

    for st in reached_required:
        entries = artifacts.get(st)
        if not entries:
            fail(f"стадия '{st}' достигнута (current_stage={stage}, profile={profile}), "
                 "но артефактов для неё нет")

    # finding обкатки 6: released ⇒ должно быть доказательство поставки. Кит не видит код
    # в произвольном репо, но честный прокси — released при НУЛЕ done-артефактов = дрейф
    # «reality/blueprint разошлись» (фича помечена выпущенной, а сделанного нет).
    # v3.27.4 WP5: feature.status=released требует SHA-verified DeliveryReceipt, а не просто done-артефакт.
    # Done-артефакт может быть problem statement из discovery — это не доказательство поставки.
    if feature.get("status") == "released":
        any_done = any(e.get("status") == "done"
                       for entries in artifacts.values() if isinstance(entries, list)
                       for e in entries if isinstance(e, dict))
        if not any_done:
            fail("feature.status=released, но ни один артефакт не 'done' — нет доказательства "
                 "поставки (reality/blueprint дрейф; пометьте реальные артефакты done или снимите released)")

        # Политика 2026-09-21: DeliveryReceipt требуем ТОЛЬКО если процесс фичи включает стадию
        # delivery. Ключ — стадия `delivery` в РЕШЁННЫХ required-стадиях профиля (тот же набор
        # `set(PROFILES[profile])`, по которому reached_required пересекает per-stage проверки выше,
        # см. ~:112). Фича, чей profile НЕ содержит delivery, никогда не заявляла поставку — и
        # требовать доказать её нельзя (иначе кит выдаёт ложную «докажи доставку» лёгким/руками
        # веденным фичам). Ключ — именно членство стадии, а НЕ имя профиля: lean-фича, реально
        # прошедшая delivery (delivery ∈ lean), доказательство приносит как прежде.
        #
        # ПРИМЕЧАНИЕ (честно): оба текущих профиля (full, lean) содержат delivery, поэтому для
        # сегодняшних фич поведение НЕ меняется — исключение сработает лишь для профиля/фичи, чьи
        # required-стадии delivery не включают. Это делает правило самосогласованным, а не громким.
        # Гейт намеренно на членстве в профиле, а не на reached_required: released-фича, застрявшая
        # на ранней стадии (current_stage < delivery), обязана доказательство иметь как и раньше —
        # это тот же дрейф reality/blueprint, что ловит проверка any_done и долг доказательства.
        if "delivery" in set(PROFILES[profile]):
            # v3.27.4 WP5: проверяем наличие SHA-verified DeliveryReceipt
            # РЕАЛЬНЫЙ приёмник, куда пишут ВСЕ продюсеры (engine/_deliver, _reconcile_pending_delivery):
            # features/<id>/delivery-outbox/<delivery_id>.receipt.yaml. Раньше проверка читала только
            # исторические запасные пути (delivery-receipt.yaml, .ai/runtime/delivery/<id>/receipt.yaml),
            # куда никто не пишет, — и честно доставленная функция всё равно валилась. Читаем outbox
            # ПЕРВЫМ (тот же порядок, что и канонический reader lifecycle.work_view), потом запасные.
            # Слой checks зависит только от stdlib+pyyaml и не импортирует вверх — glob делаем на месте.
            outbox_dir = feature_dir / "delivery-outbox"
            outbox_receipts = (sorted(outbox_dir.glob("*.receipt.yaml"))
                               if outbox_dir.is_dir() else [])
            receipt_paths = [
                *outbox_receipts,
                feature_dir / "delivery-receipt.yaml",
                feature_dir.parent.parent / ".ai" / "runtime" / "delivery" / feature.get("id", "") / "receipt.yaml",
            ]
            receipt_found = False
            # «НЕТ РАСПИСКИ» И «НЕ СМОГ ПРОЧИТАТЬ РАСПИСКУ» — РАЗНЫЕ ОТВЕТЫ (ревизия 2026-08-11).
            # Прежде здесь стоял `except Exception: pass`, и битый YAML/нечитаемый файл давал ровно то
            # же сообщение, что отсутствие файла: «нет SHA-verified DeliveryReceipt». Блокировка при
            # этом срабатывала (fail-closed сохранялся), но владельцу называли НЕВЕРНУЮ причину — он шёл
            # создавать расписку, которая уже лежит рядом сломанной. Это тот же класс, что инвариант
            # `unknown` != `not_changed`: недоказанное обязано называться недоказанным, а не отсутствующим.
            unreadable = []
            for rp in receipt_paths:
                if rp.exists():
                    try:
                        receipt = yaml.safe_load(rp.read_text(encoding="utf-8"))
                    except (OSError, yaml.YAMLError) as exc:
                        # Узкие типы намеренно: ожидаемый отказ — это ввод-вывод или разбор. Любое
                        # другое исключение здесь — дефект валидатора, и он обязан всплыть, а не
                        # маскироваться под «расписки нет».
                        unreadable.append(f"{rp.name}: {type(exc).__name__}")
                        continue
                    if receipt and receipt.get("kind") == "DeliveryReceipt" and receipt.get("sha_verified") is True:
                        receipt_found = True
                        break
            if not receipt_found:
                _why = (f" Найден файл расписки, но прочитать его не удалось ({'; '.join(unreadable)}) — "
                        f"это НЕ то же, что отсутствие расписки: почините файл, а не создавайте новый."
                        if unreadable else "")
                _msg = ("feature.status=released, но нет SHA-verified DeliveryReceipt — "
                        "done-артефакт недостаточно для доказательства поставки. "
                        "Требуется DeliveryReceipt с sha_verified=true (PR смержён, SHA совпадает с "
                        "remote)." + _why)
                if str(feature.get("id")) in _debt_ids(feature_dir):
                    # Историческая поставка: доказательства нет и восстановить его нечем. Долг признан
                    # явно (см. DEBT_REL) — находка остаётся видимой, но прогон не валит.
                    debt(_msg + " Признано долгом: функция выпущена до появления требования "
                                "(закрывается следующей настоящей доставкой или записью SHA владельцем).")
                else:
                    fail(_msg)

    return errors, advisories


def make_demo(root: Path, *, break_file=False, break_stage=False):
    """Собрать во временной папке валидный (или намеренно сломанный) blueprint."""
    fdir = root / "demo-feature"
    (fdir / "discovery").mkdir(parents=True)
    (fdir / "prd").mkdir()
    (fdir / "discovery" / "problem-statement.md").write_text("# Problem\n", encoding="utf-8")
    if not break_file:
        (fdir / "prd" / "prd.md").write_text("# PRD\n", encoding="utf-8")
    bp = {
        "schema_version": 1, "kind": "feature-blueprint",
        "feature": {"id": "demo-feature", "name": "Demo", "status": "in-progress",
                    "current_stage": "bad-stage" if break_stage else "definition"},
        "artifacts": {
            "discovery": [{"path": "discovery/problem-statement.md", "status": "done"}],
            "definition": [{"path": "prd/prd.md", "status": "draft"}],
            "analytics": [{"path": "analytics/tracking-plan.md", "status": "planned"}],
        },
    }
    (fdir / "blueprint.yaml").write_text(yaml.safe_dump(bp, allow_unicode=True), encoding="utf-8")
    return fdir


def validate_dir(feature_dir: Path):
    """Совместимость: только блокирующие ошибки (так её зовёт `run_report`)."""
    return validate_dir_full(feature_dir)[0]


def graph_findings(feature_dir: Path, graph_path: Path, current_stage: str):
    """Реальность vs blueprint: релиз в графе при ранней стадии blueprint."""
    findings = []
    try:
        g = yaml.safe_load(graph_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return [("WARN", f"knowledge graph не читается: {exc}")]
    nodes = {n["id"]: n for n in g.get("nodes") or [] if isinstance(n, dict) and n.get("id")}
    my_node = None
    for n in nodes.values():
        bp = n.get("blueprint")
        if n.get("type") == "feature" and bp:
            if (graph_path.parent / bp).resolve() == (feature_dir / "blueprint.yaml").resolve():
                my_node = n
                break
    if my_node is None:
        return [("WARN", "feature не привязана к knowledge graph (нет узла с blueprint на этот каталог)")]
    released = any(e.get("from") == my_node["id"] and e.get("type") == "delivered-by"
                   for e in g.get("edges") or [])
    if released and current_stage in STAGES and STAGES.index(current_stage) < STAGES.index("release"):
        findings.append(("PROBLEM",
                         f"реальность обогнала blueprint: в графе фича delivered-by (выпущена), "
                         f"а current_stage='{current_stage}' — стадии между "
                         f"{current_stage} и release не заполнены и не declined"))
    return findings


def build_report(feature_dir: Path, graph_path: Path | None):
    report = {"feature_dir": str(feature_dir), "blueprint_errors": [],
              "stages": {}, "findings": [], "verdict": None}

    report["blueprint_errors"] = validate_dir(feature_dir)
    for e in report["blueprint_errors"]:
        report["findings"].append(("PROBLEM", f"blueprint: {e}"))

    bp = {}
    bp_path = feature_dir / "blueprint.yaml"
    if bp_path.exists():
        try:
            bp = yaml.safe_load(bp_path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            bp = {}
    current = ((bp.get("feature") or {}).get("current_stage")) or "?"
    report["current_stage"] = current
    reached_set = set(STAGES[:STAGES.index(current) + 1]) if current in STAGES else set()
    gen = load_generation(feature_dir).get("artifacts", {})

    filled = declined = missing = skeletons = total = 0
    for st in STAGES:
        entries = (bp.get("artifacts") or {}).get(st) or []
        row = {"filled": 0, "draft_or_done_untouched": 0, "planned": 0, "declined": 0, "missing": 0}
        for e in entries:
            if not isinstance(e, dict) or not e.get("path"):
                continue
            total += 1
            status = e.get("status", "planned")
            path = feature_dir / e["path"]
            if status == "declined":
                declined += 1
                row["declined"] += 1
                continue
            if not path.exists():
                missing += 1
                row["missing" if status != "planned" else "planned"] += 1
                if status in ("done", "draft"):
                    report["findings"].append(
                        ("PROBLEM", f"{st}/{e['path']}: status={status}, но файла нет"))
                continue
            rec = gen.get(e["path"])
            untouched = bool(rec) and artifact_sha(path.read_bytes()) == rec.get("generated_sha")
            if untouched:
                skeletons += 1
                row["draft_or_done_untouched" if status in ("done", "draft") else "planned"] += 1
                if status in ("done", "draft"):
                    report["findings"].append(
                        ("PROBLEM", f"{st}/{e['path']}: помечен {status}, но это незаполненный скелет"))
                elif st in reached_set:
                    report["findings"].append(
                        ("PROBLEM", f"{st}/{e['path']}: незаполненный скелет достигнутой стадии — "
                                    "заполните или пометьте declined с причиной"))
            else:
                filled += 1
                row["filled"] += 1
        report["stages"][st] = row

    report["coverage"] = {"total": total, "filled": filled, "declined": declined,
                          "skeletons": skeletons, "missing_or_planned": total - filled - declined - skeletons}

    if graph_path and graph_path.exists():
        report["findings"] += graph_findings(feature_dir, graph_path, current)

    # кросс-артефактная консистентность (v2.3): tracking-plan <-> dashboard-spec
    ca_problems, ca_warns, _skip = vca.check_feature(feature_dir)
    report["findings"] += [("PROBLEM", p) for p in ca_problems]
    report["findings"] += [("WARN", w) for w in ca_warns]

    retro = (bp.get("artifacts") or {}).get("retrospective") or []
    retro_done = any(isinstance(e, dict) and e.get("status") in ("done", "draft")
                     and (feature_dir / e.get("path", "")).exists() for e in retro)
    if not retro_done:
        report["findings"].append(("WARN", "retrospective не заполнена — уроки прогона не зафиксированы"))

    problems = [f for lvl, f in report["findings"] if lvl == "PROBLEM"]
    report["verdict"] = "PROBLEM" if problems else ("WARN" if report["findings"] else "OK")
    return report

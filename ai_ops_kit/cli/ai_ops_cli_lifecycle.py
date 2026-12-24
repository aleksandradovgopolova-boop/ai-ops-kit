"""Проб-свободные intent-хендлеры жизненного цикла и управления, вынесенные из
`ai_ops_cli_intents`.

Здесь живут обработчики намерений вокруг онбординга, планирования и governance:
`onboard` / `reach` / `team` / `replan` / `governance` / `bootstrap` / `health` / `roadmap`
/ `doctor` / `new` / `discuss` и хелпер `_copy_affects_from_plan`. Ни одна строка не несёт
мутационных проб (охраняемые строки остаются в `ai_ops_cli.py`).

Регистрация обработчиков делается в `ai_ops_cli`. Модуль НЕ импортирует `ai_ops_cli` на
верхнем уровне — обращения к его хелперам идут ленивым импортом внутри функции.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# Декоратор `_intent` и реестр `_INTENT_HANDLERS` живут в `ai_ops_cli`; регистрация этих функций —
# там же, расширением общего for-цикла. `_say`/`_wid_for` (инфраструктура main/диспетча) остаются
# в `ai_ops_cli` — сюда они приходят ленивым импортом внутри функции, поэтому цикла импорта нет.


def _reject_missing_execution(intent, child_root, preview_mode):
    """Срез packages: не обещать выполнение без реально доставленного движка."""
    anchors = {"status": ("lifecycle/active_work.py",), "plan": ("engine/run_plan.py",),
               "run": ("engine/run_plan.py", "engine/ai_ops_run.py"),
               "do": ("engine/run_plan.py", "engine/ai_ops_run.py"), "resume": ("engine/ai_ops_run.py",)}
    required = ("engine/run_plan.py",) if preview_mode else anchors.get(intent, ())
    managed = (Path(child_root) / ".ai/managed/ai_ops_kit").resolve()
    if not required or not Path(__file__).resolve().is_relative_to(managed):
        return False
    if all((managed / anchor).is_file() for anchor in required):
        return False
    from ai_ops_kit.shared.child_config import read_optional_config
    cfg = read_optional_config(child_root)
    packages = cfg.get("packages") if isinstance(cfg, dict) else None
    if not isinstance(packages, list) or not packages or "ai-ops-execution" in packages:
        return False  # не скрывать поломку полной поставки, а отказать только выбранному срезу
    print(f"Команда '{intent}' требует пакет ai-ops-execution. "
          "Добавьте его в packages в .ai-ops.yaml, затем выполните ./ai-ops update.", file=sys.stderr)
    return True


def _intent_onboard(task, child_root, signals, a):
    import yaml
    js = a.json
    from ai_ops_kit.shared import project_detector
    from ai_ops_kit.cli.ai_ops_cli import _say   # единый путь наружу, живёт в ai_ops_cli
    prof = project_detector.detect(child_root)
    out = child_root / ".ai" / "repository-profile.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(prof, allow_unicode=True, sort_keys=False), encoding="utf-8")
    # Соответствие Архитектурной конституции: первичный отчёт-РЕКОМЕНДАЦИИ владельцу (#846). Advisory,
    # не блок. Пишется в protected-зону дочки (.ai/project/**), кит его при update не затирает.
    conf_rel = None
    try:
        from ai_ops_kit.checks import constitution_conformance as _cc
        _findings = _cc.conform(child_root)
        _local = _cc.load_local_rules(child_root)         # локальные правила дочки из её уроков (#849)
        conf_out = child_root / ".ai" / "project" / "constitution-conformance.md"
        conf_out.parent.mkdir(parents=True, exist_ok=True)
        conf_out.write_text(_cc.render_report(_findings, local=_local), encoding="utf-8")
        conf_rel = str(conf_out.relative_to(child_root))
        _conf_summary = _cc.summary(_findings)
    except (ImportError, OSError, ValueError):           # отчёт-советчик не должен ронять онбординг
        _conf_summary = None
    # voluntary-child-registration: решение об отметке — РЕАЛЬНАЯ часть онбординга. По умолчанию
    # (флага нет) не создаётся ничего — инвариант opt-in; явный флаг записывает решение владельца.
    # Сети нет ни в одной ветке — кит ничего никуда не отправляет.
    from ai_ops_kit.engops import child_registry as _reg
    reach = getattr(a, "reach", None)
    reach_recorded = None                                 # для JSON: что записано ("registered"/"declined") или None
    if reach == "register":
        _reg.register(child_root)
        reach_recorded = "registered"
    elif reach == "decline":
        _reg.decline(child_root)
        reach_recorded = "declined"
    if js:
        print(json.dumps({"written": str(out), "profile": prof,
                          "conformance_report": conf_rel, "reach": reach_recorded},
                         ensure_ascii=False, indent=2))
    else:
        _say(child_root, "from_onboarding_profile", prof, str(out.relative_to(child_root)))
        if conf_rel:
            print(f"\n  Соответствие конституции: {_conf_summary}")
            print(f"  Отчёт с рекомендациями: {conf_rel}")
        if reach == "register":
            # Явное «да»: отметка записана анонимно и локально, без сети.
            print("\n  Отметились: анонимно и без телеметрии — кит ничего никуда не отправляет.")
            print("  Охват обновится, когда владелец кита периодически соберёт отметившиеся проекты "
                  "(reach collect).")
        elif reach == "decline":
            # Явное «нет»: ничего не создано, онбординг это не затрагивает.
            print("\n  Отметку отклонили: ничего не создано, онбординг это не затрагивает.")
        elif not _reg.has_decided(child_root):
            # Решения ещё нет -> ОДИН РАЗ задаём явный вопрос да/нет. По умолчанию НЕ отмечаемся и
            # НИЧЕГО не создаём в этой ветке (иначе отказ перестал бы быть безопасным и молчаливым).
            print("\n  Отмечаемся? Это добровольно и без телеметрии — кит ничего никуда не отправляет "
                  "(запишем имя проекта + версию кита + дату + анонимный id, без путей и почты).")
            print("  Да:  ./ai-ops onboard . --reach register   (или ./ai-ops reach register .)")
            print("  Нет: ./ai-ops onboard . --reach decline    (или ./ai-ops reach decline .)")
            print("  Охват потом обновляется, когда владелец кита периодически собирает отметившиеся "
                  "проекты (reach collect).")
    return 0


def _intent_reach(task, child_root, signals, a):
    """Добровольная отметка о подключении и охват — БЕЗ телеметрии (voluntary-child-registration).

    Подкоманда — первым словом (как у backlog/products). Всё opt-in, рукой владельца, без сети:
      register|decline|forget|status|summary  — в дочке (child_root);
      coverage                                  — в ките (child_root = корень кита);
      collect                                   — списком дочек, зовётся модулем (не одним токеном).
    Без подкоманды — показать состояние отметки. Обработчик проб-свободен (пишет обычные локальные
    файлы `.ai/reach/*`, мутационных git-проб не несёт), поэтому живёт здесь, а не в ai_ops_cli.py.
    """
    from ai_ops_kit.engops import child_registry as cr
    js = a.json
    sub = (task or "").strip().lower()
    root = child_root

    if sub == "adoption":
        from ai_ops_kit.cli import adoption as adoption_cli
        return adoption_cli.main(["status", str(root)])

    if sub in ("", "status"):
        rep = cr.registration_state(root)
        print(json.dumps(rep, ensure_ascii=False, indent=2) if js else cr.render_state(rep))
        return 1 if rep["errors"] else 0

    if sub == "register":
        p, created, rec = cr.register(root)
        if js:
            print(json.dumps({"path": str(p), "created": created, "registration": rec},
                             ensure_ascii=False, indent=2))
        else:
            print(f"Отмечено: {rec['project']} (анонимный id {rec['id']}, версия кита "
                  f"{rec.get('kit_version') or 'н/д'}). Запись локальна — кит её никуда не отправляет; "
                  "поделиться можешь ты сам. Отозвать: ./ai-ops reach forget ." if created
                  else f"Уже отмечено: {rec['project']} (id {rec['id']}).")
        return 0

    if sub == "decline":
        cr.decline(root)
        print(json.dumps({"decision": "declined"}, ensure_ascii=False, indent=2) if js
              else "Отметка отклонена. Ничего не создано, онбординг это не затрагивает. "
                   "Передумать: ./ai-ops reach register .")
        return 0

    if sub == "forget":
        removed = cr.forget(root)
        print(json.dumps({"removed": removed}, ensure_ascii=False, indent=2) if js
              else f"Согласие отозвано: удалено записей — {len(removed)}.")
        return 0

    if sub == "summary":
        # Продуктовый статус берём из УЖЕ существующего Product Passport и впрыскиваем ВНИЗ (engops
        # не тянет planning — тот же приём, что health->contract). Паспорт с пробелом -> в сводке
        # пробел: снимок переносит verified/inferred/unknown как есть, ничего не выдумывая.
        ps = None
        try:
            from ai_ops_kit.planning import passport_generator
            ps = cr.product_status_snapshot(passport_generator.sections(Path(root)))
        except Exception:  # noqa: BLE001 — паспорт не обязан собираться; тогда статус честно unknown
            ps = None
        p, rep = cr.write_summary(root, product_status=ps)
        if js:
            print(json.dumps(dict(rep, saved_to=str(p)), ensure_ascii=False, indent=2))
        else:
            print(cr.render_summary(rep))
            print(f"  Сохранено: {p} — поделиться можно, передав этот файл владельцу кита.")
        return 0

    if sub == "coverage":
        rep = cr.coverage(root)
        print(json.dumps(rep, ensure_ascii=False, indent=2) if js else cr.render_coverage(rep))
        return 1 if rep["errors"] else 0

    if sub == "collect":
        # Сбор дочек в кит зовётся модулем (интент CLI отдаёт один токен, а collect берёт список дочек).
        print(json.dumps({"ok": False, "reason": "collect зовётся модулем: "
                          "python3 -m ai_ops_kit.engops.child_registry collect <kit> <child>..."},
                         ensure_ascii=False, indent=2) if js
              else "reach collect собирает несколько дочек и зовётся модулем:\n"
                   "  python3 -m ai_ops_kit.engops.child_registry collect <корень-кита> <дочка> [<дочка>...]")
        return 2

    print(f"неизвестная подкоманда '{sub}'. Есть: register | decline | forget | status | "
          "summary | adoption (в дочке) · coverage (в ките)")
    return 1


def _intent_team(task, child_root, signals, a):
    js = a.json
    # Снимок статуса команды (Фаза 4): здоровье×3 + топ-риски + блокеры + следующие задачи +
    # milestone. Агрегатор из intelligence; CLI зовёт его вниз. Только чтение.
    from ai_ops_kit.intelligence import team_sync
    try:
        status = team_sync.team_status(Path(child_root))
    except Exception as e:  # noqa: BLE001 — сбор статуса не обязан ронять команду CLI
        print(f"ОШИБКА: статус команды не собран: {e}")
        return 1
    if js:
        print(json.dumps(status, ensure_ascii=False, indent=2, default=str))
        return 0
    print(team_sync._render(status))
    return 0


def _intent_replan(task, child_root, signals, a):
    js = a.json
    # Autonomous Replanning (Фаза 5, капстоун): оркестратор из intelligence, CLI зовёт его вниз.
    # Без --apply — read-only отчёт (превью). С --apply — записывает переприоритизацию (класс A):
    # обратимо, состав работ не меняет, авторский plan.yaml/main не трогает, kill-switch/policy/
    # budget=0 внутри модуля.
    from ai_ops_kit.intelligence import replan_loop
    root = Path(child_root)
    if getattr(a, "apply", False):
        try:
            res = replan_loop.apply_reprioritization(root)
        except Exception as e:  # noqa: BLE001 — запись не обязана ронять команду CLI
            print(f"ОШИБКА: перепланирование не применено: {e}")
            return 1
        if js:
            print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        else:
            print(f"перепланирование [{res['status']}]: {res.get('reason')}")
            if res.get("written"):
                print(f"артефакт: {res['written']} (авторский план и main не тронуты)")
        return 0
    try:
        report = replan_loop.replan_report(root)
    except Exception as e:  # noqa: BLE001 — отчёт не обязан ронять команду CLI
        print(f"ОШИБКА: отчёт-перепланирование не построен: {e}")
        return 1
    if js:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(replan_loop.format_report(report))
    return 0


def _intent_governance(task, child_root, signals, a):
    js = a.json
    # Governance-обзор (Фаза 4): активная политика автономии + журнал решений AI + переопределения
    # человека. ТОЛЬКО ЧТЕНИЕ: enforcement (policy_engine.enforce) сознательно не трогаем — где он
    # включается в путь исполнения, решается отдельно; здесь показываем состояние governance.
    from ai_ops_kit.governance import decision_boundary, decision_log, human_override, policy_engine
    root = Path(child_root)
    try:
        policy = policy_engine.load_policy(root)
    except policy_engine.PolicyInvalid as e:
        print(f"ОШИБКА политики: {e}")
        return 1
    decisions = decision_log.ai_decisions(root)
    ovr = human_override.overrides(root)
    # Граница решений (#631): три оси действия РАЗОМ -> имя класса + причина. Классифицируем текущее
    # действие по сигналам вызова; без сигналов это профиль по умолчанию (fail-closed COLLABORATIVE).
    boundary = decision_boundary.evaluate(signals)
    autonomy = decision_boundary.ladder(signals, root=root, task_type=signals.get("task_type"),
                                        runtime_rights=signals.get("runtime_rights"))   # #1413
    if js:
        print(json.dumps({"policy": policy, "ai_decisions_count": len(decisions),
                          "overrides_count": len(ovr), "recent_decisions": decisions[-5:],
                          "overrides": ovr, "decision_boundary": boundary, "autonomy": autonomy},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    print(f"GOVERNANCE ПРОДУКТА ({root})")
    print(f"  политика автономии: default={policy['default']} (источник: {policy['source']})")
    for act, lvl in (policy.get("actions") or {}).items():
        print(f"    {act}: {lvl}")
    for _ln in decision_boundary.describe(boundary) + decision_boundary.describe_ladder(autonomy):
        print(_ln)
    print(f"  решений AI в журнале: {len(decisions)}; переопределений человека: {len(ovr)}")
    for e in decisions[-5:]:
        print(f"    · {e.get('date', '?')} {e.get('id', '?')}: {str(e.get('decision', ''))[:70]}")
    return 0


def _intent_bootstrap(task, child_root, signals, a):
    js = a.json
    # BOOTSTRAP: онбординг заканчивается работой, а не документацией. Пишет ТОЛЬКО с --apply и
    # ТОЛЬКО отсутствующее; заготовку кита заменяет (в ней нет фактов о продукте), настоящий
    # план — никогда.
    from ai_ops_kit.planning import product_bootstrap as _boot
    from ai_ops_kit.planning import contours as _contours
    from ai_ops_kit.planning import delivery_plan as _dp
    from ai_ops_kit.planning import repo_audit as _ra
    from ai_ops_kit.cli.ai_ops_cli import _say   # единый путь наружу, живёт в ai_ops_cli
    try:
        # Аудит — один раз на команду: сухой прогон и запись смотрят на ОДНИ факты, иначе между
        # «вот что создам» и «создал» могла бы оказаться разница, которую человек не просил.
        _und = _ra.run(child_root)
        boot = _boot.plan(child_root, _und)
    except (_contours.ModelCorrupt, _dp.PlanCorrupt) as e:
        print(f"ОШИБКА: {e}")
        return 1
    applied = bool(getattr(a, "apply", False))
    rep = _boot.apply(child_root, boot, _und) if applied else boot
    if js:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        _say(child_root, "from_bootstrap", rep, applied=applied)
        if not applied and rep["will_write"]:
            print(f"\n  Записать: ./ai-ops bootstrap --apply")
    return 1 if rep.get("error") else 0


def _intent_health(task, child_root, signals, a):
    import yaml
    js = a.json
    from ai_ops_kit.intelligence import product_health
    cand = [child_root / "product" / "product-health.yaml",
            child_root / ".ai" / "product-health.yaml",
            child_root / "product-health.yaml"]
    src = next((p for p in cand if p.is_file()), None)
    if not src:
        from ai_ops_kit.ui import presenter
        aud = presenter.audience_from_config(child_root)
        print(presenter.render(presenter.from_product_health(None), audience=aud))
        return 1
    report = product_health.compute(yaml.safe_load(src.read_text(encoding="utf-8")))
    if js:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        from ai_ops_kit.ui import presenter
        aud = presenter.audience_from_config(child_root)
        print(presenter.render(presenter.from_product_health(report), audience=aud))
    return 0


def _intent_roadmap(task, child_root, signals, a):
    js = a.json
    if (task or "").strip().lower() == "sync-issues":   # реализация в roadmap_sync_cli (ратчет размера)
        from ai_ops_kit.cli.roadmap_sync_cli import run_roadmap_sync
        return run_roadmap_sync(child_root, a)
    # PR-7 (лента 4): roadmap Now/Next/Later ВЫВОДИТСЯ из плана (цели + исходы), а не пишется
    # руками. Команда read-only: строит три горизонта и сверяет их с авторским ROADMAP.md.
    # Авторскую сторону разбирает существующий roadmap.py — второй правды об одном горизонте нет.
    from ai_ops_kit.planning import roadmap_manager
    from ai_ops_kit.planning import delivery_plan as _plan
    try:
        rep = roadmap_manager.check(child_root)
    except _plan.PlanCorrupt as e:
        print(f"ОШИБКА: {e}")
        return 1
    if rep.get("errors"):
        for e in rep["errors"]:
            print(f"  ✗ {e}")
        return 1
    if js:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0
    labels = {"now": "СЕЙЧАС В РАБОТЕ", "next": "СЛЕДУЮЩИЙ РЕЗУЛЬТАТ", "later": "ПОЗЖЕ"}
    for h in ("now", "next", "later"):
        block = rep["roadmap"].get(h) or []
        print(f"{labels[h]}:")
        if not block:
            print("  (пусто)")
        for d in block:
            # Слаг — технический якорь; счётчик исходов подаём человеку словами, а не «0/2».
            name = d.get("title") or d["goal"]
            anchor = f" ({d['goal']})" if name != d["goal"] else ""
            print(f"  • {name}{anchor}: "
                  f"{roadmap_manager.humanize_outcomes(d['reached'], d['total'])}")
    if not rep["authored_present"]:
        print("  · авторского обзора-файла ROADMAP.md нет — сверять с ним нечего (третье состояние)")
    for dv in rep["deviations"]:
        print(f"  ⚠ расхождение с обзором: {dv}")
    return 0


# v3.36.13 (session-command-reaches-the-child): команда doctor показывает готовность дочки.
def _intent_doctor(task, child_root, signals, a):
    js = a.json
    from ai_ops_kit.lifecycle import child_doctor
    rep = child_doctor.assess(child_root)
    if js:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(child_doctor.render(rep))
    # Ненулевой код — ТОЛЬКО на блокерах: замечание («допишите имя проекта») не отказ.
    return 1 if rep.get("blocking") else 0


def _copy_affects_from_plan(child_root, wid):
    """Перенести `affects` из элемента плана с этим id в WorkItem. -> перенесённое или None.

    Это ЕДИНСТВЕННЫЙ законный источник `affects`: заявление человека в `planning/plan.yaml`. Кит не
    заявляет за автора — прежний засев по типу задачи выдумывал заявление и ловил на нём сам себя.
    Нет элемента плана с этим id — поле остаётся пустым, и это честно: заявления действительно не
    было. Тихо ничего не делает при недоступности плана: создание фичи не обязано падать из-за него.
    """
    import yaml as _yaml
    try:
        from ai_ops_kit.planning import delivery_plan as _dp
        plan = _dp.load(child_root)
    except Exception:                                  # noqa: BLE001 — план не обязан существовать
        return None
    if not plan:
        return None
    item = next((w for w in _dp.items(plan) if str(w.get("id")) == str(wid)), None)
    declared = (item or {}).get("affects") or {}
    if not declared:
        return None
    wp = Path(child_root) / "features" / str(wid) / "workitem.yaml"
    if not wp.is_file():
        return None
    try:
        data = _yaml.safe_load(wp.read_text(encoding="utf-8")) or {}
    except _yaml.YAMLError:
        return None
    if data.get("affects"):
        return None                                    # уже объявлено — не перезаписываем
    data["affects"] = dict(declared)
    data["affects_source"] = f"planning/plan.yaml -> {wid}"
    wp.write_text(_yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return declared


def _intent_new(task, child_root, signals, a):
    js = a.json
    from ai_ops_kit.lifecycle import workitem
    from ai_ops_kit.gates import spec_levels
    from ai_ops_kit.engine import run_plan
    from ai_ops_kit.cli.ai_ops_cli import _say, _wid_for   # инфраструктура, живёт в ai_ops_cli
    if not signals.get("task_type"):
        signals["task_type"] = run_plan.build_plan(dict(signals, task_text=task or ""))["base_workflow"]
    wid = _wid_for(task, signals, a.feature)
    workitem.start(str(child_root / "features"), wid, task or wid,
                   task_type=signals.get("task_type"), risk=signals.get("risk"))
    # v3.35.1 (ревью перед квалификацией): засев `affects` ПО ТИПУ ЗАДАЧИ УБРАН. Кит записывал
    # `{engineering_quality_security: true}` всем шести инженерным типам, а `reconcile` читал это
    # как заявление АВТОРА — и на каждой обычной задаче выдавал major-находку «источник истины не
    # обновлён», потому что задача не трогает DevelopmentProcess.md. Кит ловил себя же.
    # Теперь `affects` берётся ТОЛЬКО из плана: если элемент с этим id объявлен в
    # `planning/plan.yaml`, его заявление переносится в WorkItem — это настоящее заявление
    # человека и настоящая связь уровней. Нет элемента — поле остаётся пустым, и гейт называет
    # затронутые контуры информацией, а не расхождением.
    _copy_affects_from_plan(child_root, wid)
    sp, created, spec_rep = spec_levels.create_spec(child_root, wid, signals)
    if js:
        print(json.dumps({"workitem_id": wid, "workitem": f"features/{wid}/workitem.yaml",
                          "spec": str(sp), "spec_created": created,
                          "spec_added": spec_rep["added"]}, ensure_ascii=False, indent=2))
    else:
        _say(child_root, "from_new_feature", wid, task or wid, created,
             f"./ai-ops specify \"{task or '<задача>'}\" --feature {wid}")
    return 0


def _intent_specify(task, child_root, signals, a):
    """v2.110 Real Spec-First: `specify` РЕАЛЬНО создаёт spec-артефакт нужной глубины (не превью).

    Исход 3 (#768, obs 8a891ce7): раскрытие ЭСКАЛАЦИИ формы считаем по СЫРЫМ сигналам — ДО того как
    ниже проставим task_type (иначе провизорность потерялась бы: доопределённый task_type выглядит
    как заявленный тип). Симметрично #838 на шаге plan, но об УРОВНЕ и РАЗДЕЛАХ формы.

    #863 (живой zero-touch прогон): `--answers "слово=ответ; …"` записывает ответы ОБЫЧНЫМИ
    СЛОВАМИ в уже созданный spec.yaml — владелец не открывает файл вовсе. Разбор и запись живут в
    `ai_ops_kit.shared.spec_answers` (общий модуль: те же слова использует и presenter в подсказке
    `answer_command`, и это разбор). Применяем ответ ДО пересчёта coverage — иначе только что
    заполненные разделы попали бы в `blocking_missing`, будто их и не назвали."""
    from ai_ops_kit.gates import spec_levels
    from ai_ops_kit.engine import run_plan
    from ai_ops_kit.shared import spec_answers
    from ai_ops_kit.cli.ai_ops_cli import _say   # единый путь наружу, живёт в ai_ops_cli
    child_root = Path(child_root)
    spec_provisional, spec_disclosure = spec_levels.escalation_disclosure(signals)
    if not signals.get("task_type"):
        signals["task_type"] = run_plan.build_plan(dict(signals, task_text=task or ""))["base_workflow"]
    wid = a.feature or run_plan.build_plan(dict(signals, task_text=task or ""))["workitem_id"]
    # F-029: create_spec ДОПИСЫВАЕТ разделы, если уровень поднялся с прошлого раза. Раньше здесь
    # приходило «уже существует», а сообщение звало заполнить разделы, которых в файле не было.
    sp, created, spec_rep = spec_levels.create_spec(child_root, wid, signals, overwrite=a.force)
    ans_rep = {"applied": [], "unmatched": [], "error": None}
    if getattr(a, "answers", None):
        ans_rep = spec_answers.apply_answers(child_root, wid, a.answers)
    cov = spec_levels.assess_from_artifacts(signals, child_root, wid)
    _disc = spec_disclosure or {}
    if a.json:
        print(json.dumps({"path": str(sp), "created": created, "added": spec_rep["added"],
                          "add_error": spec_rep["error"],
                          "answers_applied": ans_rep["applied"],
                          "answers_unmatched": ans_rep["unmatched"],
                          "answers_error": ans_rep["error"],
                          # Исход 3: форма может быть предварительной — называем это ДО заполнения.
                          "spec_provisional": spec_provisional,
                          "level_if_escalated": _disc.get("level_if_escalated"),
                          "sections_if_escalated": _disc.get("sections_if_escalated"),
                          "coverage": cov}, ensure_ascii=False, indent=2))
        return 0
    try:
        shown = sp.relative_to(child_root)
    except ValueError:
        shown = sp
    # Готовая команда ответить СЛОВАМИ на то, что ещё осталось (не файл, не JSON): пример из первых
    # нескольких вопросов, чтобы строка не разрасталась на весь L2/L3 список.
    _answer_words = spec_answers.answer_words_for(cov["blocking_missing"][:3])
    _answer_command = None
    if _answer_words:
        _pairs = "; ".join(f"{w}=..." for w in _answer_words)
        # #958: feature id (wi-…) детерминирован от текста задачи — кит резолвит ту же фичу по
        # тексту без `--feature`, поэтому в человеко-обращённую команду id не подставляем.
        _answer_command = f'./ai-ops specify "{task or "<задача>"}" --answers "{_pairs}"'
    # obs e09fe515 (поле 20.08.2026): подсказка после specify вела СРАЗУ на `run --execute`, минуя
    # plan. Заявленный путь кита — specify -> plan -> run; следующий шаг — `plan`.
    _say(child_root, "from_specification", shown, created, cov["level_name"],
         cov["sections"], cov["blocking_missing"],
         f"./ai-ops plan \"{task or '<задача>'}\"",
         spec_rep["added"], spec_rep["error"],
         spec_provisional, _disc.get("sections_if_escalated"), _disc.get("level_if_escalated"),
         _answer_command, ans_rep["applied"], ans_rep["unmatched"], ans_rep["error"],
         task=task, level_reason=cov.get("level_reason"))
    return 0


def _intent_discuss(task, child_root, signals, a):
    js = a.json
    from ai_ops_kit.cli.ai_ops_cli import _say, _wid_for   # инфраструктура, живёт в ai_ops_cli
    wid = _wid_for(task, signals, a.feature)
    from ai_ops_kit.shared.work_areas import artifact_path
    draft = artifact_path(child_root / "features", wid, "discovery-draft.md")
    draft.parent.mkdir(parents=True, exist_ok=True)
    if not draft.is_file():
        draft.write_text(
            f"# Discovery: {task or wid}\n\n"
            "## Проблема\n_TODO: какую боль решаем, чьи слова_\n\n"
            "## Пользователи и JTBD\n_TODO_\n\n"
            "## Гипотезы\n_TODO: если … то … потому что …_\n\n"
            "## Как измерим\n_TODO: сигнал успеха_\n\n"
            "## Открытые вопросы / риски\n_TODO_\n\n"
            "## Что НЕ делаем (scope out)\n_TODO_\n", encoding="utf-8")
        created = True
    else:
        created = False
    if js:
        print(json.dumps({"workitem_id": wid, "draft": str(draft), "created": created},
                         ensure_ascii=False, indent=2))
    else:
        _say(child_root, "from_discovery_draft", draft.relative_to(child_root), created)
    return 0



def _prepare_automatic_roots(root, wid, signals, base, *, session_identity=None, execution_policy=None):
    """Ordinary automatic route can compile a bounded fresh goal without model calls."""
    from ai_ops_kit.engine import atomic_planner
    options = dict(session_identity=session_identity, execution_policy=execution_policy)
    atomic_planner.prepare_literal_goal(root, wid, signals, base, **options)
    return _automatic_roots(root, wid, signals, base, **options)


def _automatic_roots(root, wid, signals, base, *, session_identity=None, execution_policy=None):
    """Opt-in saved, independent roots only. No model/clone/write during admission."""
    import hashlib
    import os
    import itertools
    import re
    import yaml
    from ai_ops_kit.engine import parallel_planner, parallel_live, run_plan, atomic_planner
    from ai_ops_kit.shared import budget as budgets, gitio
    root = Path(root).resolve()
    snapshots = {}

    def read(name):
        p = root / name
        if (any(q.is_symlink() for q in (p, *p.parents) if q.is_relative_to(root))
                or not p.resolve().is_relative_to(root)):
            raise ValueError("automatic unsafe saved input")
        raw = p.read_bytes()
        snapshots[name] = hashlib.sha256(raw).hexdigest()
        data = yaml.safe_load(raw)
        if not isinstance(data, dict):
            raise ValueError("automatic saved artifact must be an object")
        return data

    try:
        cfg = read(".ai-ops.yaml") if (root / ".ai-ops.yaml").exists() else {}
        economy = cfg.get("session_economy") or {}
        enabled = economy.get("auto_parallel_independent_roots", False)
        if not isinstance(enabled, bool):
            raise ValueError("automatic opt-in must be boolean")
        if not enabled:
            return None
        if not isinstance(wid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", wid):
            raise ValueError("automatic unsafe goal identity")
        candidates = ("work-graph.yaml", ".ai/runtime/work-graph.yaml", f"features/{wid}/work-graph.yaml")
        paths = [p for p in candidates if (root / p).exists()
                 or any(q.is_symlink() for q in (root / p, *(root / p).parents) if q.is_relative_to(root))]
        if not paths:
            return None
        if len(paths) != 1:
            raise ValueError("automatic ambiguous saved WorkGraph")
        wg = read(paths[0])
        shape = {"schema_version": int, "kind": str, "id": str, "feature": str, "execution_mode": str,
                 "packages": list, "integration_order": list, "aggregate_verification": list}
        if (set(wg) - {'goal_plan_intent'} != set(shape) or any(type(wg[k]) is not t for k, t in shape.items())
                or wg["schema_version"] != 1 or wg["kind"] != "WorkGraph"
                or not re.fullmatch(r"WG-[0-9]{3,}", wg["id"]) or wg["feature"] != wid):
            raise ValueError("automatic invalid/wrong-feature WorkGraph")
        intent_name = wg.get('goal_plan_intent')
        intent = None
        if 'goal_plan_intent' in wg:
            if intent_name != f'features/{wid}/goal-plan-intent.yaml':
                raise ValueError('automatic invalid goal plan intent path')
            intent = read(intent_name)
        pkgs = wg["packages"]
        for p in pkgs:
            if (not isinstance(p, dict) or set(p) - {"id", "write_scope", "depends_on", "shared_contracts"}
                    or not isinstance(p.get("id"), str) or not p.get("id") or p["id"] == wid
                    or any(not isinstance(p.get(k, []), list) or any(not isinstance(x, str) or not x for x in p.get(k, []))
                           for k in ("write_scope", "depends_on", "shared_contracts")) or not p.get("write_scope")):
                raise ValueError("automatic invalid saved package")
        ids = [p["id"] for p in pkgs]
        if not ids or len(set(ids)) != len(ids) or sorted(wg["integration_order"]) != sorted(ids):
            raise ValueError("automatic invalid package identity/integration order")
        if wg["aggregate_verification"] != ["implementation_verification"]:
            raise ValueError("automatic unsupported aggregate verification")
        pkgs = wg["packages"]
        if wg["execution_mode"] not in ("parallel", "hybrid") or any(p.get("depends_on") for p in pkgs):
            raise ValueError("automatic supports independent roots only; dependencies retained")
        if len(pkgs) < 2:
            return None
        if any(k not in atomic_planner.AUTOMATIC_ECONOMY_KEYS and v is not None for k, v in economy.items()):
            raise ValueError("automatic unsupported global/session/USD hard ceiling")
        binding = gitio.resolve_base(root, base)
        if not binding.get("resolved") or gitio.git(root, "rev-parse", "HEAD")[1] != binding["base_sha"]:
            raise ValueError("automatic requires current immutable base SHA")
        entry = gitio.git(root, "ls-tree", binding["base_sha"], "--", ".ai-ops.yaml")[1].split()
        blob = gitio.git(root, "hash-object", "--no-filters", ".ai-ops.yaml")[1]
        mode = "100755" if (root / ".ai-ops.yaml").stat().st_mode & 0o111 else "100644"
        if entry[:3] != [mode, "blob", blob]:
            raise ValueError("automatic config bytes/mode must match executable base tree")
        task_map, package_signals, declarations, contracts = {}, {}, [signals.get("execution_budget")], {}
        caller_plan = run_plan.build_plan(signals, wid)
        for identity in [wid, *[p["id"] for p in pkgs]]:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", identity):
                raise ValueError("automatic unsafe identity")
            wi = read(f"features/{identity}/workitem.yaml")
            plan = read(f"features/{identity}/run-plan.yaml")
            saved = read(f"features/{identity}/run-settings.yaml")
            sig = dict(saved["signals"])
            policy, current = saved.get("policy") or {}, execution_policy or {}
            if (any(policy.get(k) and not current.get(k) for k in
                    ("author", "review", "sandbox", "baseline_diff", "require_fix"))
                    or policy.get("max_steps", 40) < current.get("max_steps", 40)
                    or (policy.get("base_binding") or {}).get("base_sha", binding["base_sha"]) != binding["base_sha"]
                    or any(sig.get(k) is not None for k in ("budget", "budget_contract"))):
                raise ValueError("automatic cannot weaken saved execution policy")
            scopes = [s for p in pkgs if identity == wid or p["id"] == identity for s in p["write_scope"]]
            if policy.get("write_scope") and not parallel_live._scope_ok(scopes, policy["write_scope"])[0]:
                raise ValueError("automatic scope exceeds saved policy")
            sig["task_text"] = wi["task"]
            expected = run_plan.build_plan(sig, identity)
            if (wi.get("id") != identity or not isinstance(wi.get("task"), str) or not wi["task"].strip()
                    or plan.get("workitem_id") != identity or saved.get("workitem_id") != identity
                    or saved.get("kind") != "run-settings" or wi.get("workflow") != expected["base_workflow"]
                    or any(plan.get(k) != expected[k] for k in ("base_workflow", "gates", "required_tracks", "task_hash"))
                    or wi.get("human_approval_required") or sig.get("destructive")):
                raise ValueError("automatic saved policy/identity mismatch")
            declarations.extend([plan.get("execution_budget"), sig.get("execution_budget")])
            if identity != wid:
                task_map[identity], package_signals[identity] = wi["task"], sig
            elif (any(caller_plan[k] != expected[k] for k in ("base_workflow", "gates"))
                  or signals.get("task_text", wi["task"]) != wi["task"]):
                raise ValueError("automatic caller policy differs from saved root")
        for p in pkgs:
            for scope in p["write_scope"] + p.get("shared_contracts", []):
                if (not scope or scope in (".", "/") or Path(scope).is_absolute() or ".." in Path(scope).parts
                        or any(c in scope for c in "*?[:\\") or not (root / scope).resolve().is_relative_to(root)
                        or any(q.is_symlink() for q in (root / scope, *(root / scope).parents) if q.is_relative_to(root))):
                    raise ValueError("automatic requires concrete contained scopes/contracts")
            for contract in p.get("shared_contracts", []):
                rc, sha, _ = gitio.git(root, "rev-parse", f"{binding['base_sha']}:{contract}")
                if rc or gitio.git(root, "cat-file", "-t", sha)[1] != "blob":
                    raise ValueError("automatic contract must be fixed in base")
                if parallel_planner._overlap([contract], [s for q in pkgs for s in q["write_scope"]]):
                    raise ValueError("automatic contract is writable")
                contracts[contract] = sha
        if any(not parallel_planner.can_parallel(a, b)[0] for a, b in itertools.combinations(pkgs, 2)):
            raise ValueError("automatic scopes are not disjoint")
        if intent is not None and (set(intent) != {'schema_version', 'kind', 'feature', 'base_sha', 'files'}
                or type(intent.get('schema_version')) is not int or intent['schema_version'] != 1
                or intent['kind'] != 'GoalPlanIntent' or intent['feature'] != wid or intent['base_sha'] != binding['base_sha']
                or intent['files'] != {k: v for k, v in snapshots.items() if k not in ('.ai-ops.yaml', intent_name)}):
            raise ValueError('automatic goal plan intent/source mismatch')
        budget = budgets.resolve_budget(None, *declarations)
        if budget.max_model_calls is None:
            raise ValueError("automatic requires declared shared max_model_calls")
        budget.ensure_execution_supported()
        return {"work_graph": wg, "task_map": task_map, "budget": budget, "contract_shas": contracts,
                "admission": {"base_sha": binding["base_sha"], "graph_path": paths[0], "inputs": snapshots, "identity": session_identity or f"pid:{os.getpid()}"},
                "package_signals": package_signals}
    except (OSError, KeyError, TypeError, yaml.YAMLError, budgets.BudgetExceeded) as exc:
        raise ValueError(f"automatic saved admission unavailable: {exc}") from exc

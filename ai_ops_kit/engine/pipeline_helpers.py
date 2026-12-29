#!/usr/bin/env python3
"""General helper functions for the execution pipeline.

Extracted from execution_pipeline.py — profile summary, intake evidence,
gate checklist, reviewable gates, YAML parsing, openspec validation.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from ai_ops_kit.gates import gate_executor


def work_produced(rep) -> bool:
    """Была ли РЕАЛЬНО произведена работа в этом прогоне. -> bool.

    ОДИН ПРЕДИКАТ НА ВСЕХ ПОТРЕБИТЕЛЕЙ. Счётчик `loop.applied_writes` считает правки, прошедшие
    через брокера, — и это НЕ то же самое, что «работа сделана»: writer уровня `claude -p` правит
    файлы своими инструментами, `sed -i` правит через shell, а модель может закоммитить сама.
    Из-за подмены одного другим ии-среда дважды за день получила «код не написан — правок 0» при
    живом коммите, и работа помечалась blocked: по отчёту кит выглядел неработающим, хотя работал.

    Ground truth — git: есть коммит и в нём есть файлы. Счётчик брокера остаётся запасным путём для
    не-git деревьев, где сверять не с чем.
    """
    rep = rep or {}
    commit = rep.get("commit") or {}
    if commit.get("sha") and (commit.get("changed_files") or []):
        return True
    return ((rep.get("loop") or {}).get("applied_writes") or 0) > 0


def _stacks_human(profile):
    """['python (pip)', 'node (pnpm)'] из профиля любой формы: словари detect() или строки-языки."""
    out = []
    for s in (profile or {}).get("stacks") or []:
        if isinstance(s, dict):
            lang = s.get("language") or "?"
            pm = s.get("package_manager")
            out.append(f"{lang} ({pm})" if pm else str(lang))
        elif s:
            out.append(str(s))
    return out


def delivery_pending(rep) -> bool:
    """Работа готова на ветке, а новых правок в этом прогоне нет. -> bool.

    B2-20 (повтор незакрытой B2-12, живой прогон 14.08.2026): `resume` завершённой-но-НЕДОСТАВЛЕННОЙ
    работы снова звал писателя, получал ноль правок — делать уже нечего — и хоронил готовый
    READY_FOR_PR в `blocked: код не написан`. Работа с коммитом на ветке исчезала из активного
    состояния, и владелец видел «кит не справился» там, где кит справился и ждал доставки.

    Предикат отвечает ровно на этот вопрос и живёт рядом с `work_produced`, потому что это его
    обратная сторона: там «работа произведена СЕЙЧАС», здесь «произведена РАНЬШЕ и ждёт заявки».
    """
    rep = rep or {}
    return bool((rep.get("resume") or {}).get("reused_branch")) and not work_produced(rep)


def acceptance_blocks_ready(acceptance_criteria) -> tuple:
    """Приёмка НЕ пускает работу в READY_FOR_PR? -> (block: bool, reason | None).

    Блокирует, когда: `verified` и есть `unmet` (B2-30); ЛИБО `attempted` без `verified` — судья
    приёмки поднят и отработал, но сверка не состоялась (green-means-checked). Судью не поднимали
    вовсе (`attempted=False`) — НЕ блокируем (граница #176). Разбор — в
    tests/unit/test_acceptance_rubber_stamp_not_ready.py.
    """
    ac = acceptance_criteria or {}
    if not ac.get("declared"):
        return False, None                       # нечего сверять — нечем и блокировать
    if ac.get("verified"):
        if ac.get("unmet"):
            return True, (f"сверка приёмки состоялась: НЕ ВЫПОЛНЕНО {len(ac.get('unmet') or [])} "
                          f"из {ac.get('count')} ({', '.join(ac.get('unmet') or [])}) — задача не "
                          f"доведена, READY_FOR_PR объявлять нельзя")
        return False, None
    if ac.get("attempted"):
        return True, ((ac.get("reason") or "приёмка объявлена, но сверка не состоялась")
                      + " — судья приёмки был поднят, но результат с критериями не сверил; закрыть "
                        "можно сверкой судьёй, который читает результат, либо приёмкой человеком")
    return False, None


def _profile_summary(profile):
    stacks = profile.get("stacks") or []
    langs = ", ".join(s.get("language", "?") for s in stacks) or "не определён"
    cmds = {}
    for s in stacks:
        for k, v in (s.get("commands") or {}).items():
            if v and k not in cmds:
                cmds[k] = v
    return f"Стек: {langs}. Команды проверки: {cmds or 'нет'}."


# Соответствие required_evidence гейта intake_completeness входным сигналам.
INTAKE_SIGNAL_MAP = {"classified_type": "task_type", "size": "size", "risk": "risk"}

# Что кит классифицирует САМ: task_type выводит роутер (run_plan.build_plan -> base_workflow),
# поэтому спрашивать его у пользователя не нужно. Всё остальное — продуктовое суждение вызывающего:
# вывести размер и риск из репозитория нечем, а угадать их значило бы сфабриковать evidence
# блокирующего гейта. Значит, их надо ЗАПРОСИТЬ до старта, а не завалить гейт после прогона.
DERIVED_INTAKE_FLAGS = {"classified_type"}

# Словари значений — из мест, где они реально используются: size ниже сверяется с
# atomic_planner.SIZE_FILES, risk — уровни эскалации spec_levels (critical/high -> L3).
INTAKE_SIGNAL_VALUES = {
    "size": ("small", "medium", "large", "xl"),
    "risk": ("low", "medium", "high", "critical"),
}


def missing_intake_signals(signals):
    """Обязательные intake-сигналы, которых нет во входе, — с допустимыми значениями.

    Источник истины — `required_evidence` гейта intake_completeness в quality/gates.yaml, а не
    список в коде: иначе он разойдётся с реестром (тот же класс дрейфа, что checks_count).

    Зачем: без `size` блокирующий гейт intake_completeness падает «бездоказательным pass», но
    узнаётся это только ПОСЛЕ прогона — в живой квалификации так сгорело 6 прогонов из 6, один
    из них 36 минут. Спросить надо до старта."""
    sig = signals or {}
    try:
        gate = (gate_executor.load_gates() or {}).get("intake_completeness") or {}
        required = list(gate.get("required_evidence") or [])
    except Exception:   # noqa: BLE001 — недоступный реестр не должен ронять прогон
        required = list(INTAKE_SIGNAL_MAP)
    out = []
    for flag in required:
        if flag in DERIVED_INTAKE_FLAGS:
            continue
        key = INTAKE_SIGNAL_MAP.get(flag, flag)
        if not sig.get(key):
            out.append({"flag": flag, "signal": key,
                        "allowed": list(INTAKE_SIGNAL_VALUES.get(key) or [])})
    return out


def intake_signals_command(missing):
    """Готовая строка ответа: `--signals '{"size":"small"}'`. -> строка или None.

    Отдельная функция, потому что эту же строку печатает человекочитаемый слой, а собирать её
    вторым способом значило бы завести второе правило: разойдутся именно в допустимых значениях.
    """
    if not missing:
        return None
    example = ", ".join(f'"{m["signal"]}":"{m.get("example", (m["allowed"] or ["<значение>"])[0])}"' for m in missing)
    return f"--signals '{{{example}}}'"


def intake_signals_hint(missing, task="<задача>"):
    """Готовая к печати подсказка: чего не хватает и как это передать одной строкой."""
    if not missing:
        return None
    names = ", ".join(m["signal"] for m in missing)
    one = len(missing) == 1
    lines = [f"intake неполон: не {'задан' if one else 'заданы'} {names} — "
             f"блокирующий гейт intake_completeness {'его' if one else 'их'} требует"]
    for m in missing:
        allowed = " | ".join(m["allowed"]) if m["allowed"] else "значение"
        lines.append(f"  · {m['signal']}: {allowed}")
    lines.append(f"  добавь: {intake_signals_command(missing)}")
    return lines


def _intake_evidence(signals):
    """intake_completeness evidence из сигналов: классификация уже сделана (реальный evidence,
    не фабрикация). Маппинг сигнал->required_evidence-флаг; provided только для присутствующих."""
    sig = signals or {}
    provided = [flag for flag, key in INTAKE_SIGNAL_MAP.items() if sig.get(key)]
    if not provided:
        return None
    return {"status": "pass", "provided": provided,
            "evidence": [f"intake из сигналов: {', '.join(provided)}"]}


# v2.85 (finding аудита): гейты, которые НЕЛЬЗЯ закрывать автоматическим ревьюером той же модели —
# слишком консеквентны для self-attestation.
NO_SELF_REVIEW = {"security", "ai_red_team"}


def _reviewable_gates(gate_ids, signals):
    """v2.83/2.85: гейты плана, которые НЕЗАВИСИМЫЙ ревьюер той же модели может закрыть легитимно —
    только ai-review (writer ≠ judge), И НЕ из NO_SELF_REVIEW."""
    gates = gate_executor.load_gates()
    out = []
    for gid in gate_ids:
        if gid in NO_SELF_REVIEW:
            continue
        g = gates.get(gid) or {}
        if gate_executor.classify(g, signals) == "ai-review":
            out.append(gid)
    return out


def _gate_checklist(gate, root=None, changed_files=None):
    """Чек-лист для ревьюера: required_evidence, роль, критерии дизайна или (для ревью кода) статьи
    Архитектурной конституции и, если переданы изменённые файлы, машинные находки по ним.

    Тот же текст уходит и в промпт живого ревьюера (`<criteria>`), и в поле `checklist` запроса
    внешнему ревьюеру (`reviewer_handoff.open_request`) — оба зовут эту функцию."""
    req = gate.get("required_evidence", []) or []
    role = gate.get("responsible_role", "reviewer")
    parts = [f"роль: {role}"]
    if req:
        parts.append("подтверди по факту: " + ", ".join(req))
    base = "; ".join(parts)
    block = _design_criteria(gate) or _constitution_criteria(
        gate.get("id"), root=root, changed_files=changed_files)
    return f"{base}\n{block}" if block else base


def _design_criteria(gate):
    """Один чек-лист для живого ревью и handoff. Читаем только правила запущенного кита."""
    import yaml

    from ai_ops_kit.shared import _bootstrap

    gid = gate.get("id")
    if gid not in ("ux_review", "design_system_usage"):
        return ""
    name = gate.get("checklist")
    missing = "Чек-лист дизайна недоступен. Укажи пробел в проверке, не подтверждай её без данных."
    if name not in ("rules/design/ux-heuristics.yaml", "rules/design/design-system-checklist.yaml"):
        return missing
    try:
        doc = yaml.safe_load((_bootstrap.PKG / name).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        return missing
    if not isinstance(doc, dict) or doc.get("gate") != gid or not isinstance(doc.get("items"), list):
        return missing
    rows = []
    for item in doc["items"]:
        if not isinstance(item, dict) or not item.get("id") or not item.get("check"):
            return missing
        rows.append(f"- {item['id']} · {item['check']}")
    if not rows:
        return missing
    rows.append("Замеры контролов: skills/e2e-browser-testing/SKILL.md. Сошлись на артефактах проверяемой ревизии.")
    return "\n".join(rows)


# ── Статьи конституции в критериях ревьюера (#1183) ─────────────────────────────
# ЗАЧЕМ. Смысловую часть стиля и архитектуры («имя не раскрывает намерение» CODE-004, «логика не в
# своём слое» ARCH-003) линтер не поймает — её может оценить только ревьюер. Раньше ревьюер получал
# в критериях лишь роль и required_evidence и не знал, по каким статьям судить. Теперь для ревью кода
# в критерии кладутся статьи частей I (архитектура, ARCH-*) и II (код, CODE-*) — все уровни (MUST,
# MUST_NOT, SHOULD): SHOULD как раз смысловые. Преамбула HON-* — про процесс кита, SEC-* судит свой
# гейт security (NO_SELF_REVIEW), DATA-* — предметная; в ревью кода они шум.
# ИСТОЧНИК — машинный реестр `standards/architecture/rules.yaml`: только он едет в дочку (манифест,
# managed_set); тяжёлый ARCHITECTURE_CONSTITUTION.md с «подсказками агенту» — родительский, поэтому
# подсказок в критериях нет (иначе кит и дочка видели бы разное).
# РАЗМЕР ограничен: статьи — не больше `_CONSTITUTION_ARTICLES_CAP` символов, находки — не больше
# `_CONSTITUTION_FINDINGS_CAP`; не влезшее названо числом, а не молча отрезано.
# WRITER ≠ JUDGE не меняется: это критерии, вердикт по-прежнему заземляется цитатой изменённого файла.
_CONSTITUTION_PARTS = {"code_review": ("I", "II")}
_CONSTITUTION_ARTICLES_CAP = 1800
_CONSTITUTION_FINDINGS_CAP = 600
_CONSTITUTION_REL = "standards/architecture/rules.yaml"


def _constitution_rules_path(root=None):
    """Реестр Архитектурной конституции. Сперва — в проверяемом дереве `root` (в дочке кит лежит
    под `.ai/managed/`, резолв — общий `constitution_conformance.registry_path`); нет там (или `root`
    не задан) — у ЗАПУЩЕННОГО кита (`_bootstrap.PKG`: в ките — корень репо, в дочке — `.ai/managed`).
    Откат нужен: одноразовое дерево прогона может не нести `.ai/managed`, а кит его несёт всегда."""
    from ai_ops_kit.checks import constitution_conformance as _cc
    from ai_ops_kit.shared import _bootstrap
    if root:
        own = _cc.registry_path(Path(root), "architecture")
        if own.is_file():
            return own
    return _cc.registry_path(_bootstrap.PKG, "architecture")


def _load_review_articles(path, parts):
    """Статьи нужных частей из rules.yaml. -> list | None (None — реестра нет или он нечитаем)."""
    import yaml
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    rules = doc.get("rules") if isinstance(doc, dict) else None
    if not isinstance(rules, list):
        return None
    return [r for r in rules if isinstance(r, dict) and r.get("id") and r.get("part") in parts]


def _render_capped(header, lines, cap, tail):
    """Заголовок + строки, пока влезают в `cap`; остаток назван числом через `tail(n)`."""
    out, used = [header], len(header)
    for i, ln in enumerate(lines):
        if used + len(ln) + 1 > cap:
            out.append(tail(len(lines) - i))
            break
        out.append(ln)
        used += len(ln) + 1
    return "\n".join(out)


def _render_articles(articles):
    lines = [f"- {r['id']} · {str(r.get('level', '')).replace('_', ' ')} · {r.get('title', '')}"
             for r in articles]
    header = (f"Статьи Архитектурной конституции для ревью кода ({_CONSTITUTION_REL}, части I–II). "
              "Замечание по статье называй её ID; SHOULD-статьи (имена, место логики) машина не "
              "ловит — их проверяешь ты. В частности имя-транслитерация (`proverka` вместо `check`, "
              "`polzovatel` вместо `user`): алфавит латинский, но это не английское слово — линтер "
              "(CODE-011) такое пропускает, потому что судит алфавит, а не язык; английское слово "
              "вместо транслита — твой критерий (CODE-004). Вердикт по-прежнему заземляй цитатой "
              "изменённого файла:")
    return _render_capped(header, lines, _CONSTITUTION_ARTICLES_CAP,
                          lambda n: f"… не вошло статей: {n} (лимит размера) — см. {_CONSTITUTION_REL}")


def _render_findings(root, changed_files, rules_path=None):
    """Машинные находки конформанса ТОЛЬКО по изменённым файлам (пофайловые эвристики, только .py,
    дёшево: разбор AST лишь этих файлов). Статьи — из того же реестра, что показан ревьюеру.
    Сбой советчика ревью НЕ роняет (это совет, не гейт) — ревьюер видит честную строку о сбое."""
    try:
        from ai_ops_kit.checks import constitution_conformance as _cc
        findings = _cc.conform_paths(root, sorted(changed_files), rules_path=rules_path)
    except Exception as exc:  # noqa: BLE001 — любой сбой советчика -> названная строка, а не упавшее ревью
        return (f"машинная проверка конституции по изменённым файлам не выполнилась "
                f"({type(exc).__name__}) — суди без неё")
    if not findings:
        return "машинных находок конституции по изменённым .py-файлам нет (эвристики — только размер и вложенность)"
    lines = [f"- {f['article_id']} {f['title']}: {', '.join(f['locations'][:3])}"
             + (f" (+{len(f['locations']) - 3})" if len(f["locations"]) > 3 else "") for f in findings]
    header = "Машинные находки конституции по изменённым файлам (совет, НЕ блок; проверь чтением):"
    return _render_capped(header, lines, _CONSTITUTION_FINDINGS_CAP,
                          lambda n: f"… не вошло находок: {n} (лимит размера)")


def _constitution_criteria(gate_id, root=None, changed_files=None):
    """Блок критериев конституции для гейта. -> str ('' — гейту статьи не положены).

    Реестра нет или он нечитаем — ЧЕСТНАЯ строка «статьи недоступны», а не пустота: иначе ревьюер
    не отличил бы «судить не по чему» от «кит забыл положить». Находки по изменённым файлам — только
    если вызывающий передал `root` и `changed_files` (дорогой скан всего репо здесь не запускаем)."""
    parts = _CONSTITUTION_PARTS.get(gate_id)
    if not parts:
        return ""
    path = _constitution_rules_path(root)
    articles = _load_review_articles(path, parts)
    if not articles:
        block = f"статьи конституции недоступны: реестр {_CONSTITUTION_REL} не найден или пуст — суди без них"
    else:
        block = _render_articles(articles)
    # находки — только при известном реестре: без статей конформанс молчал бы, и «находок нет» солгало бы
    if articles and root is not None and changed_files is not None:
        block += "\n" + _render_findings(root, changed_files, rules_path=path)
    return block


def _parse_yaml_block(text):
    """Достать YAML-артефакт из ответа author-модели. v3.0-rc5 (finding живого прогона kimi): терпимо к
    РАЗНЫМ стилям вывода моделей — несколько ```-блоков, проза вокруг, YAML без ограды после текста."""
    import yaml
    # `import re` здесь был дублем модульного (строка 10) — снят ревизией 2026-08-11.
    if isinstance(text, dict):
        return text
    s = text or ""
    candidates = []
    for m in re.finditer(r"```[ \t]*[A-Za-z0-9]*\n(.*?)```", s, re.S):
        candidates.append(m.group(1))
    for marker in ("schema_version:", "kind:"):
        i = s.find(marker)
        if i >= 0:
            candidates.append(s[i:])
    candidates.append(s)
    for c in candidates:
        try:
            data = yaml.safe_load(c)
        except yaml.YAMLError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _specification_mode(work_root):
    """Режим берётся только из фактического config; ложноподобные значения не opt-out."""
    import yaml
    root = Path(work_root).resolve()
    path = root / '.ai-ops.yaml'
    if not path.exists():
        return 'openspec'
    if not path.resolve().is_relative_to(root) or path.stat().st_size > 1024 * 1024:
        raise ValueError('небезопасный config спецификации')
    try:
        config = yaml.safe_load(path.read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError('config спецификации не прочитан') from exc
    if not isinstance(config, dict):
        raise ValueError('config спецификации должен быть object')
    setting = config.get('openspec', {})
    if not isinstance(setting, dict):
        raise ValueError('openspec должен быть object')
    # Не сужаем прежде допустимый config: неизвестные значения сохраняют строгий
    # прежний CLI-путь. Только настоящий boolean False выбирает native validator.
    value = setting.get('enabled', True)
    return 'native-spec-first' if type(value) is bool and value is False else 'openspec'


def _native_specification_evidence(work_root, wid, signals=None):
    """Проверить реальные Spec-First и требования; никогда не утверждать openspec_valid."""
    import hashlib
    import yaml
    from ai_ops_kit.gates import spec_levels
    from ai_ops_kit.checks import requirements_artifact
    root = Path(work_root).resolve()
    relative = (f'features/{wid}/spec.yaml', f'.ai/runplan/{wid}/requirements.yaml')
    errors, hashes, docs = [], {}, []
    try:
        for name in relative:
            path = root / name
            if not path.resolve().is_relative_to(root) or path.stat().st_size > 1024 * 1024:
                raise ValueError('небезопасный артефакт спецификации')
            raw = path.read_bytes()
            hashes[name] = hashlib.sha256(raw).hexdigest()
            docs.append(yaml.safe_load(raw))
        spec, requirements = docs
        if (not isinstance(spec, dict) or type(spec.get('schema_version')) is not int or spec['schema_version'] != 1
                or spec.get('kind') != 'spec' or spec.get('workitem_id') != wid
                or not isinstance(spec.get('sections'), dict)):
            raise ValueError('Spec-First не принадлежит текущей работе или имеет неверную форму')
        declared = spec.get('signals', {})
        if not isinstance(declared, dict):
            raise ValueError('signals спецификации должен быть object')
        level = spec.get('level')
        if type(level) is not int or level not in range(4):
            raise ValueError('неверный уровень спецификации')
        # Сохранённый уровень и фактические сигналы не позволяют понизить глубину.
        level = max(1, level, spec_levels.classify(dict(declared, **(signals or {})))['level'])
        for sid in spec_levels.required_sections(level):
            entry = spec['sections'].get(sid)
            if not isinstance(entry, dict):
                errors.append(f'{sid}: отсутствует раздел')
                continue
            status = entry.get('status')
            if status == 'not_applicable':
                if not isinstance(entry.get('note'), str) or not entry['note'].strip():
                    errors.append(f'{sid}: нет обоснования неприменимости')
            elif status != 'complete':
                errors.append(f'{sid}: раздел не завершён')
            else:
                content = entry.get('content')
                if (not isinstance(content, str) or not content.strip()
                        or re.fullmatch(r'(?i)\s*(?:todo|tbd|pending|заполнить|не заполнено)[.\s]*', content)):
                    errors.append(f'{sid}: нет конкретного содержания')
        errors.extend(requirements_artifact.check(requirements))
        if isinstance(requirements, dict) and requirements.get('workitem_id', wid) != wid:
            errors.append('requirements artifact относится к другой работе')
    except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError) as exc:
        errors.append(str(exc))
    return {'status': 'fail' if errors else 'pass',
            'provided': [] if errors else ['native_spec_valid', 'requirements_covered'],
            'blockers': errors, 'artifact_hashes': hashes,
            'evidence': [f'native-spec-first: {name}' for name in relative],
            'warnings': ['OpenSpec явно отключён проектом; CLI не исполнялся. Проверены реальные native артефакты.']}


def _openspec_validate(work_root, change_id):
    """v2.89: прогнать НАСТОЯЩИЙ openspec CLI на произведённом change. -> (available, ok, output)."""
    if _specification_mode(work_root) != 'openspec':
        return False, False, 'OpenSpec явно отключён проектом; требуется native-spec-first evidence'
    try:
        r = subprocess.run(["openspec", "validate", change_id, "--strict"],
                           cwd=str(work_root), capture_output=True, text=True, timeout=120,
                           env={**os.environ, "OPENSPEC_TELEMETRY": "0"})
        return True, r.returncode == 0, (r.stdout + r.stderr)[-600:]
    except FileNotFoundError:
        return False, False, "openspec CLI не найден в PATH (npm i -g @fission-ai/openspec)"
    except subprocess.TimeoutExpired:
        return True, False, "openspec validate: timeout"


def _authoring_specs():
    """v2.86: артефакт-гейты, которые движок умеет ЗАКРЫВАТЬ производством артефакта + детерминированной
    проверкой ФОРМЫ (не «качества»). specification обрабатывается ОТДЕЛЬНО."""
    # Чистые проверки формы живут ВНИЗ, в пакете `checks` (слой primitives): зовём их вниз, без
    # восходящего ребра engine -> validation (лента №5).
    from ai_ops_kit.checks import requirements_artifact as vra
    from ai_ops_kit.checks import plan_artifact as vpa
    return {
        "requirements": ("requirements.yaml", vra, "requirements-artifact",
                         "requirements: список объектов {id, statement (тестируемое требование), "
                         "acceptance: [сценарии приёмки]}"),
        "plan_readiness": ("plan.yaml", vpa, "plan-artifact",
                           "work_packages: [{id, summary, depends_on: [id,...]}], "
                           "write_scope: [пути]"),
    }

# Запуск скриптом ОБЪЯСНЯЕТ модуль, а не молчит (ревизия 2026-08-11).
#
# Здесь стояло `sys.exit(selftest())`, а сама функция удалена в v3.30 вместе с переносом
# селфтестов в pytest: любой запуск падал с `NameError`. Просто убрать блок — тоже неверно:
# модуль остаётся запускаемой точкой входа (`python3 -m ai_ops_kit.engine.pipeline_helpers`), и молчаливый
# выход с кодом 0 — тот самый дефект «ноль и есть симптом».
# Поэтому вход делает осмысленную работу — печатает назначение модуля, как `invariants.py`.
# Проверки модуля — в `tests/unit/`.
if __name__ == "__main__":
    print(__doc__)
    print("Проверки этого модуля — в tests/unit/ (pytest), отдельного --selftest нет с v3.30.")

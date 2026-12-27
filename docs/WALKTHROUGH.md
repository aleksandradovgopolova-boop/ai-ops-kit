# Walkthrough — от маршрута до отчёта по гейтам

Этот пример запускает маршрутизацию и стадии workflow через CLI с mock-провайдером.
Он показывает, как читать отчёт и отличать решение по гейтам от подтверждения результата.
Для работы в Codex или Claude Code начните с [быстрого старта](QUICKSTART.md),
где описаны подключение агента и границы проверки.

```bash
KIT=$(pwd)            # корень клона ai-ops-kit в подготовленном Python-окружении
PROJ=$(mktemp -d)
git -C "$PROJ" init -q
git -C "$PROJ" -c user.name=Demo -c user.email=demo@example.invalid commit -q --allow-empty -m "Start demo"
```

## Шаг 1. Установить кит в проект

```bash
python3 "$KIT/installer/ai_ops.py" init "$PROJ"
cd "$PROJ"
```

Полная установка добавляет контракты и реестры в `.ai/managed/`, команды для Claude Code
в `.claude/commands/` и настройки проекта в `.ai-ops.yaml`.

## Шаг 2. Посмотреть решение маршрутизатора

Для задачи «добавить фильтр по статусу в списке заказов» передадим маршрутизатору
готовую классификацию и посмотрим, какой workflow он выбирает.

```bash
PYTHONPATH="$KIT" python3 -m ai_ops_kit.devtools.ai_route_cli '{"task_type":"feature","risk":"low","reasoning_complexity":"high","confidentiality":"internal","available_providers":["anthropic"],"available_runtimes":["claude-code"]}'
# -> workflow: ENGINEERING, human_approval_required: false, с обоснованием в reasons
```

**Критический риск переопределяет тип задачи** и требует ручного одобрения:

```bash
PYTHONPATH="$KIT" python3 -m ai_ops_kit.devtools.ai_route_cli '{"task_type":"feature","risk":"critical","confidentiality":"internal","available_providers":["anthropic"],"available_runtimes":["claude-code"]}'
# -> workflow: CRITICAL, human_approval_required: true
#    reason: "critical risk overrides declared task_type"
```

## Шаг 3. Посмотреть заблокированный mock-прогон

```bash
PYTHONPATH="$KIT" python3 -m ai_ops_kit.providers.orchestrator run QUICK "поправить опечатку в README" "$PROJ" --workitem-id demo-quick
# -> BLOCKED: 4 стадии пройдены, но блокирующие гейты не выполнены:
#    intake_completeness, implementation_verification
cat "$PROJ/.ai/runtime/workitems/demo-quick/GateReport.json"   # машиночитаемый отчёт
```

Оркестратор помечает этот прогон `blocked`, потому что отчёт содержит незакрытые
блокирующие гейты. Mock демонстрирует стадии без вызова модели и без выполнения
пользовательской задачи. Для вызова модели явно выберите провайдера и передайте ключ
через окружение.

```bash
export ANTHROPIC_API_KEY=…   # ключ только в env
PYTHONPATH="$KIT" python3 -m ai_ops_kit.providers.orchestrator run QUICK "…" "$PROJ" --provider anthropic
# Стадии вызывают реальную модель. Без ключа команда завершится ошибкой.
```

## Шаг 4. Сравнить учебный отчёт с доказательствами приёмки

`--evidence` читает файл по `schemas/gate-evidence.schema.json`, а `--collect-evidence`
собирает вердикты reviewer-стадий. Массивы `provided` в учебном файле перечисляют
имена полей, которые ожидают гейты. Команда нужна, чтобы увидеть разницу между
статусом `blocked` и отметкой о проверенном evidence.

```bash
cat > "$PROJ/demo-evidence.json" <<'JSON'
{"intake_completeness": {"status": "pass", "provided": ["classified_type", "size", "risk"]},
 "implementation_verification": {"status": "pass",
   "provided": ["build_passed", "lint_passed", "typecheck_passed", "tests_passed", "tested_revision"]}}
JSON
PYTHONPATH="$KIT" python3 -m ai_ops_kit.providers.orchestrator run QUICK "поправить опечатку в README" "$PROJ" --workitem-id demo-quick --fresh --evidence "$PROJ/demo-evidence.json"
```

Оркестратор печатает `OK`. В `GateReport.json` при этом `blocked: false`,
`evidence_verdict.verified: false`, а у гейтов `tested_revision` и `provenance`
равны `null`, списки `checks` и `evidence` пусты. Этот прогон не выполняет тесты,
сборку или независимое ревью изменений. Один `status: pass` без требуемых полей executor отклоняет,
но наличие имён в `provided` само по себе не подтверждает, что проверки прошли.

Для приёмки запустите применимые проверки на итоговой ревизии. Сохраните команды,
результаты и ссылки на отчёты CI для этой ревизии, приложите независимое ревью там,
где оно требуется, и сверьте их с изменениями. В отчёте `evidence_verdict.verified: true`
означает, что хотя бы один пройденный применимый гейт классифицирован как
детерминированный и имеет `provenance: FACT`.
В [быстром старте](QUICKSTART.md) см. раздел «Как принять результат».

## Шаг 5. CRITICAL — строгий путь с независимым ревью и одобрением

```bash
PYTHONPATH="$KIT" python3 -m ai_ops_kit.gates.gate_executor CRITICAL
# JSON содержит evaluated_gates, unmet_gates и blocked: true
```

CRITICAL описывает отдельные стадии `security-review` и `code-review`, а решение
one-way-door оставляет человеку. Отдельный вызов `gate_executor` печатает отчёт и
возвращает `0` при успешном формировании JSON, в том числе при `blocked: true`.
Смотрите `blocked` и `unmet_gates` в отчёте. Для обязательных PR-проверок используйте
настройки CI продукта из раздела 4 [справочника CLI](guides/cli-workflow.md).

## Что вы только что увидели

1. Маршрутизатор выбирает workflow по сигналам задачи. Критический риск требует одобрения.
2. Оркестратор показывает, какие гейты блокируют текущий прогон.
3. Отчёт помогает найти недостающие проверки. Для приёмки сверяйте реальные результаты
   с итоговой ревизией.

---

## Часть B. Продуктовый blueprint (отдельный слой) — фича от идеи до вердикта

Для продуктовых фич кит ведёт машиночитаемый blueprint (проблема → определение →
аналитика → релиз → ретроспектива) с одним CI-вердиктом. Кратко:

```bash
PYTHONPATH="$KIT" python3 -m ai_ops_kit.shared.generate_artifacts new features demo "Каталог на API-слое" --profile lean
PYTHONPATH="$KIT" python3 -m ai_ops_kit.shared.generate_artifacts scaffold features/demo --stage discovery
PYTHONPATH="$KIT" python3 -m ai_ops_kit.lifecycle.run_report features/demo
# -> PROBLEM: незаполненные скелеты (созданный-но-пустой артефакт не считается работой)
```

Заполните discovery по существу (какую проблему решаем, чем докажем), двигайтесь по
стадиям (артефакт достигнутой стадии — заполнен **или** `status: declined` + причина),
и добейтесь единого вердикта:

```bash
PYTHONPATH="$KIT" python3 -m ai_ops_kit.validation.validate_cross_artifacts features/demo   # событие дашборда без tracking plan -> PROBLEM
PYTHONPATH="$KIT" python3 -m ai_ops_kit.validation.validate_feature_blueprint features/demo
PYTHONPATH="$KIT" python3 -m ai_ops_kit.lifecycle.run_report features/demo                  # -> ВЕРДИКТ: OK
```

Ключевые инварианты слоя: скелеты детерминированные — содержание ваше (drift-детект
отличает заполненное от пустышки); отказ легален, молчание — нет; blueprint
закрывается в том же PR, что и релиз кода (race «код уехал, бумаги остались» ловит
run_report через knowledge graph).

Пример CI для проекта приведён в разделе 4 [справочника CLI](guides/cli-workflow.md).
Распределение ответственности описано в [гайде по ролям](adoption-guide.md).

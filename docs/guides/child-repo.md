# Child Repository

AI Ops Kit устанавливается в child-репозитории как managed-пакет. Полный профиль
(`full`) содержит движок и CI-шаблоны; `minimal` — правила, хуки и диагностику,
без движка и CI по умолчанию. Командная сессия (`standard.team_session: required`) —
отдельная настройка, не профиль установки. См. [установку](installation.md) и [FAQ](../FAQ.md).

## Структура child-репозитория

```
your-project/
├── .ai/
│   ├── managed/          # AI Ops Kit (обновление по политике владельца)
│   │   ├── ai_ops_kit/
│   │   ├── registry/
│   │   └── ...
│   ├── usage/            # Usage ledger (стоимость вызовов)
│   └── runtime/          # Локальные отчёты установки/исполнения
├── features/             # Workitems (задачи)
│   └── <workitem-id>/
│       ├── workitem.yaml
│       ├── run-plan.yaml
│       ├── evidence/
│       └── lifecycle-journal.jsonl
└── ...
```

## Работа с задачами

В полном профиле — [короткий старт](../QUICKSTART.md) и [справочник CLI](cli-workflow.md).

### Создать задачу

`./ai-ops run "описание задачи" --execute` (нужен настроенный исполнитель).

### Проверить статус

`./ai-ops status`.

### Ревью

`./ai-ops review`.

### Resume (продолжить прерванную)

`./ai-ops resume`.

## Workflow

Маршрут зависит от задачи и риска. Актуальные workflow, стадии и проверки —
в `registry/workflows.yaml`; примеры — в [справочнике CLI](cli-workflow.md).

## Наблюдаемость

Агрегатные метрики и трасса WorkItem — [Kit Observability](../api/kit-observability.md)
из checkout самого кита: его devtools в дочку не поставляются. При полном профиле
стоимость локально показывает `python3 .ai/managed/ai_ops_kit/shared/usage_ledger.py .`.

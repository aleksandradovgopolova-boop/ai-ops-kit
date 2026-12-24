# Команда: ai-finish-task

## Назначение

Корректно завершить задачу и обновить знания.

## Порядок выполнения

1. Проверить наличие и применимость Final Verification на итоговых входах. Не повторять
   исполненные проверки только из-за закрытия задачи; изменение входов или непокрытый риск
   требует соответствующей проверки. Обязательный итоговый CI остаётся отдельным условием.
2. Обновить источники истины. **Если задача изменила готовность** (что-то вышло в прод,
   сменился провайдер/хранилище/деплой, область закрыта/отложена) — обновить
   `context/product/ProductStatus.md` в этом же изменении (`rules/core/ProductStatusPolicy.md`);
   это часть фичи, не «потом».
3. Подготовить release/merge handoff.
4. **Обновить repository memory (merge→memory)**: `PYTHONPATH=.ai/managed python3 -m
   ai_ops_kit.lifecycle.merge_memory record <memory-dir> <id> --summary "что изменилось"
   --areas <зоны> --decisions "…" --lessons "…"` — зафиксировать знание задачи как lessons-learned. Значимые/необратимые
   решения дополнительно занести эпизодом в `decisions/registry.yaml`.
5. Закрыть TaskState. **Записать финальный срез эффекта**: при непустом списке `packages` в `.ai-ops.yaml` без `ai-ops-product`
   пометить историю эффекта «недоступна» и не запускать запись. Иначе отсутствие
   `.ai/managed/ai_ops_kit/lifecycle/run_report.py` — ошибка поставки; ненулевой код
   не считать успешной проверкой.
   В остальных конфигурациях исполнить `PYTHONPATH=.ai/managed python3 -m
   ai_ops_kit.lifecycle.run_report features/<id> --record` — последний из ≥3 срезов за прогон (plan/implement/verify/finish).
   ВАЖНО: `<id>` должен быть **именем фичи**, к которому привязан WorkItem
   (`ai-run --feature <имя>`), а не ad-hoc `wi-<hash>` — иначе срез упадёт на новую фичу с
   1 срезом и baseline не сдвинется (finding обкатки). При доступной истории в claude-code срез пишется именно
   здесь (рантайм исполняет этот шаг), автоматической записи «за стадию» нет — не полагайся
   на неё.
6. **Снять работу с реестра активных работ**: `PYTHONPATH=.ai/managed python3 -m
   ai_ops_kit.lifecycle.active_work finish .ai/runtime/active-work.yaml <id>` — чтобы
   параллельные сессии видели, что зоны
   освободились, и conflict forecast был точным.
7. **Удалить worktree** (если создавался): `PYTHONPATH=.ai/managed python3 -m ai_ops_kit.engine.worktree remove <id>` — ветка
   сохраняется, каталог освобождается.

## Результат

TaskResult, актуальная документация и запись в memory при необходимости.

## Ограничения

Не закрывать задачу со статусом failed или с незадокументированными исключениями.

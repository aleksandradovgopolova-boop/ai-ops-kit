# Exploratory: dogfood Grok на parent ai-ops-kit (#1704)

**Не входит в основную когорту 12+12** — работа parent-репозитория кита; stratum `parent-kit-grok-dogfood`.

## До T0 (запись 10.12.2026)

- **work_id:** `aleksandradovgopolova-boop/ai-ops-kit#1704` (merged `ea21ec5`)
- **cohort / protocol_version:** exploratory / CHILD-VALUE-PROTOCOL v2
- **Дочка:** n/a (parent kit; см. [возобновление когорты](CHILD-VALUE-COHORT-RESUME-2026-12-10.md))
- **Запрос:** dogfood runtime Grok/Cursor Build как peer на parent; единая очередь `./ai-ops next` без цикла «продолжай»; own-medicine без `.ai/managed/` на ките.
- **Включена:** exploratory only / **причина исключения из 12+12:** изменение кита, не продуктовое поведение дочки.
- **Owner-led:** да / **знакомство с Kit:** высокое / **исполнитель:** cloud agent (Grok) + владелец / **runtime:** cursor-grok peer / **Kit:** post-merge main с `.ai-ops.yaml` grok-only
- **Тип / сложность:** feature / extended (инфраструктура runtime + installer + qualification)
- **Полезное поведение / приёмка:** `./ai-ops next` выбирает работу из `plan.yaml`; sync Grok layer; `init` в дочку не ломается при grok-only на parent; CI зелёный на merge.
- **Outcome:** not_applicable до доставки в дочки; для parent — договорённость «мержить когда CI зелёный».
- **historical_match:** unmatched (нет сопоставимой исторической «дочковой» пары)

## Наблюдаемые события (контекст сессии)

- **T0 (оценка):** 10.12.2026 — старт очереди dogfood (ветка `cursor/kit-grok-dogfood-queue-635c`).
- **Полезный результат:** конфиг `.ai-ops.yaml`, `kit_grok_sync`, `.cursor/commands/`, правила автономного цикла; исправление `materialize_runtime` (runtimes из child, не cwd).
- **Вмешательства владельца:** разрешение на merge при зелёном CI; снятие паузы полевого набора (отдельная работа).
- **Review/CI:** несколько итераций фиксов (CommitContract, taxonomy, installer selftest, module-size); финальный прогон required — success; PR merged.

## Ограничения записи

Время до полезного результата, активные минуты и экономика **не замерены** contemporaneous журналом до T0 — часть восстановлена из git/CI post hoc. Не использовать для сравнения «ускорения» дочек; только фиксация возобновления dogfood peer-runtime и связи с очередью плана.
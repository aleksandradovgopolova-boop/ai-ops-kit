# Журнал набора реальных работ — ии-среда

**Возобновление:** полевая пауза снята владельцем 10.12.2026 — см. [CHILD-VALUE-COHORT-RESUME-2026-12-10.md](CHILD-VALUE-COHORT-RESUME-2026-12-10.md). Когорта 12+12 здесь по-прежнему без T0 до первой включённой дочковой работы.

## Регистрация до первого старта

06.10.2026. Владелец разрешил исправление локальной проверки, выпуск и продолжение замеров;
на вопрос о дочках ответил «ии-среда». Начинаем с этой дочки. Это выбор первого продукта,
а не разрешение менять его очереди, чужие активные работы или автоматически выкладывать на прод.
Источник: текущая owner-led сессия «Проверить статус и открытые задачи», 06.10.2026.

Основа — [протокол v2](CHILD-VALUE-PROTOCOL-2026-10-05.md) и
[карточка работы](CHILD-VALUE-JOURNAL-TEMPLATE.md). Первые 12 подходящих новых запросов
ии-среды составят её часть выборки. Вторая часть и сравнительный вывод остаются открыты;
одна дочка не объявляется пилотом 12+12. Срок 28 дней начнётся только от реального T0,
которого пока нет. Версия нового выпуска фиксируется отдельным stratum: данные v4.9.3
не смешиваются молча с новым пакетом. Главная метрика этим журналом не утверждена.

## Снимок очереди и исключения до исхода

Источник: `Proektnyy-ofis/ii-sreda`, GitHub `planning/plan.yaml` и открытые issues,
прочитаны 06.10.2026, main `4d575c1a35987f58f2dc01e552cd0e36bdd84a79`.
В issues открыт #962 (инфраструктура раннеров).
Продуктовая очередь существует в плане, несмотря на отсутствие отдельных issues.

| Запрос / WorkItem | Решение до старта | Причина |
|---|---|---|
| Kit: локальная проверка перед PR (#1257) | excluded | Работа parent, а не продуктовый результат дочки |
| Новый выпуск / обновление дочки | excluded | Доставка Kit исключена протоколом |
| ii-sreda #962 | excluded | Инфраструктурный вопрос, не fix/feature поведения продукта |
| t2-4-client-paths-end-to-end | not_enrolled | Уже in_progress; начало этой работы нельзя зарегистрировать задним числом |
| t7-1-projects-as-work-container | not_enrolled | Уже in_progress; требуется новый отдельный пользовательский запрос |
| t7-3-cross-format-content-layer | not_enrolled | Уже in_progress; прежние PR не являются новыми наблюдениями |
| t7-7-scheduled-and-event-tasks | candidate | todo в плане; конкретная приёмка и новый запрос ещё не зарегистрированы |
| t7-9-curated-scenario-catalog | candidate | todo в плане; требуется конкретный новый запрос и проверяемый исход |
| gen-recon-latency-industry | candidate_pending_decision | Сам план требует решения о размене качества/времени; без него исполнение не начинается |

Ни один candidate не становится включённой работой из-за наличия строки в плане.
Подзадачи и PR одного старого запроса нельзя нарезать ради численности.

## Журнал наблюдений

| work_id | request / T0 | Тип / сложность / Kit-SHA | Полезное поведение / приёмка | Outcome baseline / окно | Historical match | Состояние |
|---|---|---|---|---|---|---|
| cv-2026-12-10-ii-sreda-1265 | #1265 RR-SE / 2026-12-10T13:53:45Z | feature / small / Kit 4.18.3 @ `8e8e7f2` | content-search error + retry, подписанный fallback | fix-window 24h | unmatched | **accepted** (T_useful 11.12.2026) |
| cv-2026-12-11-ii-sreda-1335-form-scroll | #1335 п.5 / 2026-12-11T08:37:00Z | fix / small / Kit 4.18.3 @ `a2b31d67` | форма уточнений — прокрутка к верху карточки | fix-window 24h | unmatched | **accepted** (T_useful owner-delegated 11.12) |
| cv-2026-12-11-ii-sreda-1335-thumbnails | #1335 п.4 / 2026-12-11T09:15:00Z | fix / small / Kit 4.18.3 @ `74740f1f` | миниатюры на карточках материалов | fix-window 24h | unmatched | **accepted** (T_useful owner-delegated 11.12) |

| cv-2026-12-11-dashboard-kit-onboarding | Kit sync / 2026-12-11T09:18:00Z | onboarding | dashboard-kit 4.19.0 @ `c18f5a7` | — | unmatched | **completed** |
| cv-2026-12-11-dashboard-kit-1 | #34 / 2026-12-11T10:05:00Z ⚠️ T0 позже PR (открыт 09:21:22Z, merge 10:27:04Z) — **требует сверки** | fix / small / Kit 4.19.0 @ `bcf5471` | иконки без финансовых Tabler | feature-window | unmatched | **accepted** (owner-delegated 11.12); длительность до merge **не для ускорения** |

| cv-2026-12-11-ii-sreda-work4 | #1335 п.1 / 2026-12-11T10:35:00Z | fix / small / Kit 4.18.3 @ `6a5f9cd5` | GroundingLine countUsedSources | fix-window | unmatched | **accepted** (owner-delegated 11.12) |

| cv-2026-12-11-dashboard-kit-2 | #24 / 2026-12-11T10:40:00Z ⚠️ T0 позже PR (открыт 10:33:00Z, merge 10:53:47Z) — **требует сверки** | feature / small / Kit 4.19.0 @ `cbe9f2b` | рецепты строк и loading | feature-window | unmatched | **accepted** (owner-delegated 11.12); длительность до merge **не для ускорения** |

| cv-2026-12-11-ii-sreda-work5 | #1335 п.2 / 2026-12-11T11:25:00Z | fix / small / Kit 4.18.3 @ `b4c539ec` | одна строка в Сессиях (#1437) | fix-window | unmatched | **accepted** (owner-delegated 11.12) |
| cv-2026-12-11-ii-sreda-work6 | #1335 п.3 / 2026-12-11T11:45:00Z | fix / extended / Kit 4.18.3 @ `191beaa0` | производительность срез | fix-window | unmatched | **accepted** (owner-delegated 11.12) |
| cv-2026-12-11-dashboard-kit-3 | #23 / 2026-12-11T11:25:00Z ⚠️ T0 позже PR (открыт 11:10:16Z, merge 11:33:54Z) — **требует сверки** | feature / small / Kit 4.19.0 @ `77307ea4` | slider + file upload | feature-window | unmatched | **accepted** (owner-delegated 11.12); длительность до merge **не для ускорения** |
| cv-2026-12-11-dashboard-kit-4 | #43 / 2026-12-11T11:15:00Z | fix / small / Kit 4.19.0 @ `b06a8516` | mobile sticky search (regions) | fix-window | unmatched | **accepted** (owner-delegated 11.12) |
| cv-2026-12-11-ii-sreda-work7 | #1335 п.1 / 2026-12-11T12:55:00Z | fix / small / Kit 4.18.3 @ `495c8889` | регион в форме уточнений (#1440) | fix-window | unmatched | **accepted** (owner-delegated 11.12) |
| cv-2026-12-11-dashboard-kit-5 | #36 / 2026-12-11T12:55:00Z | feature / medium / Kit 4.19.0 @ `6537ee8a` | CSV экспорт обзора (#107) | feature-window | unmatched | **accepted** (owner-delegated 11.12) |
| cv-2026-12-11-ii-sreda-work8 | #1413 / 2026-12-11T13:35:00Z | fix / small / Kit 4.18.3 @ `4b905a93` | CI pool runner (#1442) | fix-window | unmatched | **accepted** (owner-delegated 11.12) |
| cv-2026-12-11-dashboard-kit-6 | PR #80 / 2026-12-11T13:35:00Z | chore / small / Kit 4.19.0 @ `4e63dcc7` | actions/checkout v7 (#80) | fix-window | unmatched | **accepted** (owner-delegated 11.12) |
| cv-2026-12-14-dashboard-kit-7 | row-fill / 2026-12-14T12:10:23Z ⚠️ воркер coding-start 12:23:14Z — **требует сверки** | fix / small / Kit 4.19.0 @ `921e7b0` | zebra+sticky через `--row-fill` (#109) | fix-window | unmatched | **accepted** (owner-delegated 14.12); PR closed после direct squash push; elapsed до merge **не для ускорения** до сверки T0 |
| cv-2026-12-14-ii-sreda-work9 | #1335 titles / 2026-12-14T12:29:12Z | fix / small / Kit 4.18.3 @ `47955c36` | similar lookup title-only (#1444) | fix-window | unmatched | **accepted** (owner-delegated 14.12) |

Всего зарегистрированных наблюдений: **17**; завершённых по приёмке: **16** (ii-sreda 9 + dashboard-kit 7).
Автономный контур 11.12: приёмка не блокирует следующую работу.
Набор когорты открыт до +28 дней от T0 (10.12.2026).

## Метки измерения (ревью 11.12.2026)

Три работы dashboard-kit (#101/#103/#104 → journal work1–3) имеют **T0 позже открытия PR**
по GitHub (`createdAt` < записанный T0). До сверки их elapsed **не использовать** в расчётах
ускорения. T0 задним числом не переписываем. Delivery-метка = merge SHA + `mergedAt` GitHub.


## Порядок учёта следующего запроса

1. До выполнения записать исходный запрос/WorkItem, человека, runtime/model, Kit tag-SHA-digest,
   исходный SHA дочки, тип и сложность; заранее полезное поведение и приёмку владельцем.
2. До T0 записать outcome, baseline и источник; fix — окно 24 часа после доставки,
   feature — 14 дней либо заранее обоснованное другое окно. Если живого источника нет,
   это ограничение записать до старта, без обещания business effect.
3. Подобрать исторический WorkItem по исходному запросу и всем связанным PR;
   unknown runtime/исполнитель/граница запроса означает unmatched. Старые PR не считать
   готовыми парами. Сохранить время выбора и источники до нового исхода.
4. Записать ISO T0, затем события полезного результата, первого «готово», возвратов,
   вмешательств и решения владельца. Обычная приёмка отделяется от корректирующей помощи.
5. На cutoff показать пропуски, незавершённость и цепочку request/change/check/review/decision.
   После окна — фактический замер и continue/change/stop/observe. До этого outcome открыт.

Строгий первый час по трём прежним репозиториям остаётся в
[FIRST-HOUR-READOUT-2026-10-05.md](FIRST-HOUR-READOUT-2026-10-05.md): принятие и ноль
корректирующей помощи подтверждены владельцем; неизвестные тайминги не восстановлены.

## Дополнительный срез — 15.10.2026

[Одна реальная AI-led работа в ии-среде](CHILD-VALUE-AI-EXPLORATORY-2026-10-15.md)
проверена и доставлена. Это отдельный unmatched exploratory stratum с пропуском
полного T0, unknown owner acceptance/ценой и открытым 24-часовым окном; не
увеличивает owner-led когорту 12+12 и не становится доказательством ROI.

## Проверка набора — 20.10.2026

Основная когорта не пополнена задним числом. В локальном ii-sreda найдена уже начатая
`scenario-personal-reliability`: WorkItem draft, ENGINEERING; сохранение формата личных
сценариев, видимые ошибки и подтверждение удаления. Kit 4.11.1; локальный HEAD
`7b14b251acc65cdf50de4439ef3013c5f83858c1`, файлы самой работы не закоммичены.
Это один наблюдаемый исходный запрос, не отдельная работа на каждый тест или PR.

Источники прочитаны без изменения: `features/scenario-personal-reliability/workitem.yaml`
и `verification.md` в локальной дочке. Последний документ сообщает 85 целевых тестов
и применимые static/build проверки; широкий запуск завершился с падениями и skips,
поэтому зелёным не назван. Это сообщения автора работы, а не наш повторный прогон.
Выгрузка, PR, точный итоговый SHA и приёмка результата текущим каналом не подтверждены;
измеренные T0/active minutes/USD отсутствуют. Разрешение «выкатывай» не означает приёмку.
Официальный запрос расширенного запуска в той работе отклонён автоматической проверкой;
этот срез не обходит отказ и не подменяет назначенного владельца выпуска.

Классификация — `not_enrolled_already_started`; не primary, не accepted и не matched.
Состояние продолжения #1142 также не заменяется новой регистрацией: старый запрос и его
repair сохраняют общую identity. Следующий новый запрос включается только до исполнения,
с критериями, версией Kit, исходным SHA, T0, окном outcome и методикой расходов.
При отсутствии нового запроса счётчик остаётся нулём.

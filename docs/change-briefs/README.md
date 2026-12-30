# Change Brief'ы — по одному на изменение

- [Отмена проверки не является её падением](child-pulse-cancelled.md).

- [PR обновления после обычного merge — #1446](1446-merge-update-observation.md).

- [Комментарий не обнуляет план выпуска — #1446](1446-issue-comment-consistency.md).

- [Четыре P0 и экономия ресурсов — 29.12.2026](approved-product-priorities-20261229.md).

- [Непроверенный критерий и ложные отметки — #1404](1404-verification-follow-up.md).

- [Основание удаления во внешнем отчёте — #1404](1404-removed-content-evidence.md).

- [Историческая цепочка критерия в карточке работы — #1404](1404-work-audit-trace.md).

- [Продуктовый пульт команды на одном экране](team-console.md).

- [Поведение по критериям из удостоверенного пакета — #1791 / #1404](1791-attested-behavior-evidence.md).

- [Внешний аудит сохраняет ID требований — #1404 / #1791](1404-explicit-audit-criterion-ids.md).

- [Таймаут запуска и второго чтения различаются — #1796](1796-resume-deadline-fixture.md).

- [Адресный аудит нативных AI-конфигов через Agnix](agnix-targeted-audit.md).

- [Доставка сообщения при недоступном Ките — #1799](1799-hook-continuity.md).

- [Отдельный runner для шести переносимых проверок — #1792](1792-portable-check-runner.md).

- [Выпуск продукта не ждёт пульт — #1792](1792-console-isolation.md).

- [Дешёвые ратчеты до дорогих групп CI — #1792](1792-ci-preflight.md).

- [Согласованные источники дочки и семантический текст метрик — #1786](1786-child-console-source-consistency.md).

- [Единый выбор источника истины в проекте и оверлеях](4.20-overlay-resolution.md).

- [Пульт дочки берёт свои пути и свой North Star — #1626](1626-console-source-paths.md).
- [Основной Python не повторяет contracts в pipeline-e2e — #1626](1626-pipeline-e2e-dedup.md).
- [Внешний отчёт по критериям — первый срез #1404](1404-external-result-audit.md).

- [Очередь работ после сравнения с bb — 21.12.2026](product-plan-bb-20261221.md).

- [Ветка обновления несёт версию и коммит кита — #1626](1626-unique-update-branch.md).
- [Offline-корпус сравнительного пилота](comparative-pilot-offline-corpus.md).
- [Локальная история после удаления кита остаётся скрытой от Git — #1767](1767-uninstall-keeps-history-local.md).

- [Кэш кита на своём раннере сверяется с меткой версии — #1626](1626-child-ci-kit-cache.md).

- [Статический отчёт экрана остаётся на своей ревизии — #1775](1775-ui-evidence-static-provenance.md).

- [Проверки без повторов — #1776](1776-verification-without-duplicates.md).

- [Целевой профиль установки — #1778](1778-init-target-profile-isolation.md).

- [Возврат текущей лицензии кита на MIT — #1643](1643-license-return-mit.md).

- [Карточки метрик без пустого места North Star — #1613](1613-console-metric-width.md).

- [Автоматическое планирование выпуска по фактам — #1439](1439-release-replanning.md).

- [Пределы хранилища состояния и триггеры перехода на SQLite — #1415](1415-storage-spike.md).

- [Исторический план выпуска4.12.0 от30.10](next-release-4.12.0.md).

Инженерный цикл требует Change Brief ДО кода (`AGENTS.md` → «Инженерный цикл», шаблон —
`templates/quality/ChangeBrief.md`). Заполненным брифам до 2026-08-12 не было отведено места, и
это ломало сам смысл артефакта: два лежали в корне как `.ai-change-brief.md` и
`.ai-change-brief-pom.md`, причём второй получил суффикс только чтобы не затереть первый. Бриф,
который перезаписывается следующим изменением, перестаёт быть записью решения.

## Правило

Один файл на изменение, имя — `<версия>-<slug>.md`, например `3.35-product-operating-model.md`.
Файлы **не перезаписываются**: следующее изменение приносит следующий файл. Скрытых имён в корне
больше нет — бриф это документ, а не служебное состояние.

## Что здесь есть

- [План отката без неизменных архивов — #1773](1773-prepared-backup-plan.md).

- [Подготовленное обновление сохраняет owner-ссылки — #1770](1770-prepared-owner-links.md).

- [Учёт выполненного исправления предпросмотра — #1759](1759-plan-closeout.md).

- [Предпросмотр установки без записи — #1759](1759-read-only-setup-preview.md).

- [Очередность сценариев по двум продуктовым разборам — 16.12.2026](product-plan-refresh-20261216.md).

- [Учёт штатной ссылки исходников при захвате утраты — #1434](1434-loss-tracked-source-alias.md).

- [Почему работа вошла в ближайший выпуск — #1446](1446-release-selection.md).

- [Native finalize: Spec-First и человеческий red-team fallback — #1434](1434-native-finalize.md).

- [Выполненный падающий тест обязателен для mutation kill — #1482](1482-mutation-executed-test.md).

- [Preview без побочных действий — #1477](preview-has-no-effects.md).
- [Новый пользовательский ход после native handoff — #1434](1434-user-turn-continuation.md).
- [Ограниченное чтение проектных hooks — #1434](1434-hook-read-deadlines.md).

- [Интерактивная сессия без вложенной модели — #1434](1434-interactive-session.md).
- [Безопасная диагностика неизвестного источника плана выпуска](release-snapshot-diagnostics.md).
- [Блокировка неподтверждённого Claude read-only runtime — #1476](1476-claude-readonly.md).
- [Достоверность результата стенда Claude read-only — #1476](1476-qualification-verdict.md).
- [Проверка кодов возврата команд после обновления — R7](r7-upgrade-command-status.md).
- [Установленная копия кита несёт его лицензию — #1481](1481-managed-copy-keeps-kit-notice.md).
- [Полный откат неудачного обновления — #1406/R5](1406-r5-rollback-footprint.md).
- [Первый внешний пользователь: русский и английский старт](first-users-ru-en.md).
- [Подключение из checkout за три команды](three-command-setup.md).
- [История существующих package receipts — #1411](1411-receipt-history.md).

- [Локальная read-only трасса WorkItem — #1411](1411-local-trace.md).
- [Передача runtime и сессии через фасад — #1434](1434-runtime-session-identity.md).
- [Экспериментальное командное подключение — #1434](1434-team-kit-autostart.md).

- [`3.34-distribution-boundary-cleanup.md`](3.34-distribution-boundary-cleanup.md) — срез 3.34:
  `validation` переехал в `ai_ops_kit/`, замер циклов ядра стал ратчетом.
- [`3.35-product-operating-model.md`](3.35-product-operating-model.md) — срез 3.35: контур
  Planning & Execution, модель контуров продукта, Human Communication Layer.

Ревизия репозитория 2026-08-11 своего брифа не имеет намеренно: бриф пишется ДО кода и объявляет
замысел, а ревизия идёт от найденного — замысел ей предшествовать не мог. Её эквивалент, с теми
же разделами (мотив, объём, доказательства, риск), — [`../audit-report.md`](../audit-report.md).

- [Цена принятой работы — #1276](1276-accepted-work-economics.md).

- [Границы автоматизации — #1241](1241-runtime-qualification-boundaries.md).
- [Здоровье паспорта требует результата прогонов — #1257](1257-passport-health-evidence.md).

- [Запуск установки и сохраняемый журнал](setup-run-journal.md).
- [Покрытие обычного набора без повторного ночного корпуса](4.11.1-ordinary-coverage.md).
- [Независимая техническая очередь — #1321/#1322](1321-independent-technical-queue.md).
- [Импорты валидаторов без повторного исполнения сценариев](validator-bootstrap-import-only.md).

- [Сверка доставленных срезов и baseline — #1321/#1322](1321-1322-progress-reconciliation-20261020.md).
- [Компактный обзор продуктового пульта](dashboard-overview-20261020.md).
- [Согласованная трёхрядная компоновка пульта](dashboard-approved-layout-20261020.md).
- [Найденные данные качества, релизов и принятых работ](dashboard-evidence-20261020.md).

- [Ускорение малых изменений без повторной работы](priority-delivery-reuse.md) — content receipts, review и подтверждение поставки.

- [Граница собственных outputs и общий слот проверок](receipt-output-boundary.md).
- [Выборочные проверки при динамических зависимостях](4.11.2-bounded-impact-checks.md).
- [Проверка check-fast без повторного сбора всего набора](4.11.2-fast-check-no-recursive-collection.md).
- [Оставшиеся повторы перед выпуском](4.11.2-pre-release-speed-audit.md).
- [Безопасное продолжение выбора тестов по файловым импортам](file-spec-fail-closed.md).
- [Сверка старого checkout и граница файловых импортов](root-reconciliation-and-file-targets.md).
- [Запас поставки без повышения потолка](compact-managed-python.md).
- [Точечные проверки сканера](targeted-security-checks.md)

- [Ускорение выбора проверок без изменения охвата](graph-selection-speed.md).

- [Сокращение повторной подготовки графа в тестах](reuse-real-graph-fixture.md).

- [Повторное использование подготовки тестовых установок и обновлений](reuse-installer-test-environments.md).

- [Один чистый checkout для корпуса выпущенных версий](reuse-release-test-checkout.md).

- [Замер: локальная правка получает более быстрый feedback без ослабления гейтов — #1321](local-feedback-targeted-selection.md).
- [Baseline CI всего пути — #1321](ci-end-to-end-baseline.md).
- [Доставляемая команда объёма проверки `verify-scope` — #1321](verify-scope-delivered-command.md).
- [Закрытие направления цикла проверок (3/3) — #1321](1321-verification-cycle-performance-closeout.md).

- [Допуск host-slot учитывает реальную нагрузку, а не имя процесса — #1377](host-slot-load-aware-admission.md).
- [Предупреждение о дрейфе версии Python local↔CI перед пушем — #1378](1378-python-version-drift-warning.md).

- [Дубль обязательного набора PR↔merge убран; финальный полный гейт перенесён на релиз (Вариант 1) — #1376](ci-pr-merge-duplication-design.md).

- [Описание выпуска деградирует чисто, когда devtools нет в дочке — #1380](1380-release-notes-degrade-without-devtools.md).

- [Стухшие наблюдения-кандидаты можно снять (`candidates decline --why`) — #1386](decline-stale-observation-candidates.md).

- [Установленный wheel работает вне клона — #1398](1398-wheel-runtime-data.md).

- [Проверка обязательных контекстов защиты main — #1401](1401-required-contexts.md).
- [Отказы и очистка контейнерного wrapper — #1410](1410-wrapper-failures.md).

- [`1405-garden-dormant-report.md`](1405-garden-dormant-report.md) — неподключённые модули и причины карантина в отчёте уборки.

- [Наблюдающие ShellCheck/shfmt и shell policy — #1410](1410-shell-quality-pilot.md).

- [Негативные security-evals существующих ограничений — #1407](1407-agent-security-evals.md).
- [Секрет не уходит в evidence брокера ни через одно поле — #1407](1407-secret-leak-evals.md).

- [Импорты JS/TS по синтаксическому дереву в проверке слоёв дочки — #1408](1408-jsts-ast.md).

- [Защита от дублей кода доезжает до проектов — #1512](1512-child-duplicate-guard.md).

- [Advisory CRAP-измеритель — #1387](1387-crap-score-advisory.md).

- [Негодный числовой замер не увеличивает долю результата — #1399](1399-finite-outcome-evidence.md).

- [Уборка объявлений и жизненный цикл обязательных проверок — #1405](1405-garden-completion.md).
- [Одна главная мера продукта — #1400](1400-single-headline-metric.md).

- [Закрытие shell-долга и перенос решений commit-msg hook — #1410](1410-shell-thin-completion.md).

- [Strict mypy на независимом срезе контрактов — #1412](1412-strict-contracts.md).
- [Контекст как измеряемый ресурс — #1403](1403-context-resource.md).

- [Strict mypy для состояния Budget — #1412](1412-strict-budget.md).
- [Восстановление project session после неполного intake — #1434](1434-live-session-recovery.md).

- [Проектная сессия на detached checkout — #1434](1434-detached-checkout.md).
- [Спецификация до учёта исполнения и продолжение той же задачи — #1434](1434-session-preparation-resume.md).
- [Native Codex как текстовый provider pipeline — #1434](1434-native-codex-provider.md).

- [Добровольный учёт проектов — #1451](adoption-opt-in.md).
- [Период добровольного учёта по умолчанию — #1451](adoption-utc-window.md).

- [Актуализация карточек, плана и архитектурных границ02.11.2026](2026-11-02-repository-reconciliation.md).

- [Точная граница CI после реконструкции истории](history-exact-ci-cutoff.md).
- [Ручные реальные CI RSS/repeat-серии — #1409](1409-ci-rss-repeat.md).
- [Гейт скорости и памяти: время парой, память против принятой базы — #1409](1409-paired-gate.md).
- [Один обход AST внутри проверки безопасности обновления](update-security-ast-reuse.md).
- [Проект двухфазного native preflight и независимого запрета tools — #1434](1434-native-preflight-contract.md).

- [Очистка тестов сохраняет исходное дерево — #1480](1480-safe-root-cleanup.md).
- [Пилот uv и единый источник версий инструментов — #1414, #1402](1414-uv-pilot.md).
- [Граница SessionStart в native Codex 0.147.0 — #1434](1434-native-sessionstart-compat.md).
- [Продолжение через штатных агентов открытой сессии — #1434](1434-codex-native-agent-handoff.md).
- [Восстановление runtime без повторного исполнения — #1434](1434-runtime-recovery-delivery.md).
- [Конечное ожидание read-only resume — #1434](1434-resume-read-deadline.md).

- [#1451 — подтверждённое использование Kit](1451-verified-project-adoption.md)

- [#1406 — флот и репетиция обновления](1406-fleet-rehearsal.md)

- [#1483 — публичный код недоступного исполнителя](1483-cli-provider-unavailable.md)

- [#1434 — начальная задача штатного Codex host](1434-native-task-intake.md)
- [#1434 — stock update подготовленной задачи в linked worktree](1434-prepared-update.md)
- [#1446 — проверка сообщения о готовности выпуска на пульте](1446-verify-published-ready.md)
- [#1417 — установка под стек и добавление готовых навыков](1417-stack-presets.md)

- [#1434 — проверка безопасности по содержимому коммита](1434-security-commit-inputs.md)
- [#1434 — сохранение задачи при потере указателя сессии](1434-session-pointer.md)
- [#1446 — проверка фактической базы перед слиянием](1446-premerge-live-base.md)
- [#1446 — восстановление пропущенного сообщения о выпуске](1446-skipped-release-summary.md)
- [#1446 — подготовленная ветка обновления в списке дочерних проектов](1446-local-update-candidate.md)
- [#1446 — настройки владельца при подготовке ветки обновления](1446-defer-owner-config.md)
- [#1446 — причины принятия или отклонения истории выпуска](1446-release-history-observation.md)
- [#1446 — где прервался сбор состава выпуска](1446-pr-source-read.md)
- [#1434 — код выхода контроллера при подготовке сессии](1434-controller-exit.md)
- [#1434 — проверка общего реестра до начала попытки](1434-registry-preflight.md)
- [#1434 — повтор после отказа модели и завершение хода](1434-turn-completion-retry.md)
- [#1434 — проверка владельца при завершении сессии](1434-current-session-owner.md)
- [#1434 — передача исследовательского результата к finalize](1434-research-finalize-handoff.md)
- [Пульт — высота карточек по содержимому](dashboard-content-layout.md)
- [Пульт на одном экране и содержание артефактов](dashboard-one-screen.md)
- [#1434 — приёмка заключения другой модели по квитанции хоста](1434-independent-model-acceptance.md)
- [Общая типографика пульта и диалогов](dashboard-type.md)
- [Какие изменения удерживают выпуск](1446-missing-pr-checks.md)
- [Повторная сверка проверок при подготовке выпуска](1446-capture-rest-etag.md)
- [Подтверждение CI при смене префикса ETag](1446-weak-etag.md)
- [#1434 — кому передано ревью при отсутствии свидетельств хоста](1434-specialist-pending.md)
- [Версия Кита и PR обновления в выбранных проектах](1446-owner-delivery.md)
- [Ожидание проверок перед слиянием](1434-premerge-wait.md)
- [Таймаут и русские сообщения командного хука в Windows](windows-team-hook.md)
- [Ввод и завершение хода Claude на Windows](1619-windows-session-hooks.md)
- [Остаточные сбои Кита на Windows](1619-windows-remaining.md)
- [#1613 — общий продуктовый пульт дочерних проектов](1613-child-product-console.md)
- [#1613 — подтверждённые CI, публикация и метрики дочернего пульта](1613-child-console-evidence.md)
- [#1613 — контроль релизных проб без истории Git](1613-release-probe-history-isolation.md)
- [Справка init как рабочий следующий шаг](1646-init-help.md)
- [Защита от отката при обновлении](1622-update-source.md)
- [Автономный пульт проходит упаковку сайта](1613-standalone-console-fonts.md)
- [Описание и цели пульта из исходных документов](1626-console-source-text.md)
- [Источники артефактов в пульте дочернего проекта](1626-console-source-status.md)
- [Генерация чисел в продуктовой документации](1646-generated-doc-counts.md)

- [Продолжение разрешённых действий до финального ответа](1434-verified-continuation.md)
- [Счётчик гейтов в архитектурной конституции](1646-constitution-counter.md)

- [Поручение Codex-ревьюеру не меняет постановку — #1434](1434-codex-review-input.md).
- [Grok и Cursor как peer-runtime — dual path A+B](grok-cursor-runtime.md).

- [#1434 — утрата состояния и новая квалификация](1434-lost-task-requalification.md).
- [#1645 — безопасный план удаления подтверждённой установки](1645-safe-uninstall.md).

- [#1646 — следующий шаг после отказа подготовить обновление](1646-update-worktree-recovery.md).
- [Безопасная причина отказа проверки установки — #1734](1734-safe-child-diagnostics.md).
- [#1735 — готовый PID собственного потомка](1735-native-pid-fixture.md).
- [Native review: подготовка и цитаты со строками — #1434](1434-native-review-context.md).
- [1434: сохранить существующие lint hooks при prepared update](1434-preserve-native-lint-settings.md)

- [1434: передавать внешнее ожидание native-хосту без повторных обычных reviews](1434-native-external-wait.md)
- [Сторож фантомных отметок о выполнении — #1404](1404-phantom-completion.md)

- [#1434 — явная граница producer-а модельных квитанций](1434-host-producer-boundary.md)
- [#1434 — незавершающая отметка native-прогресса](1434-nonterminal-checkpoint.md)

- [Устойчивость CI к дефициту раннеров — #1806](ci-runner-resilience.md).
- [Выпуск не ждёт пульт](release-unblock-dashboard.md).

- [Сокращение поставки и повторных тестов](lean-child-delivery.md).

- [Единый доступ к состоянию установщика](4.20-installer-namespace.md).

- [Один снимок дерева для каждого контрактного инвентаря](4.20-contract-inventory-scans.md).

- [Один механизм ленивой загрузки сателлитов установщика](4.20-installer-lazy-loaders.md).
- [Один обход YAML-реестров трёх parent-валидаторов](4.20-registry-scan.md).

- [Единая сверка GitHub Issues для роадмапа и кандидатов](4.20-issue-reconciliation.md).

- [Пакетная проверка независимых строгих типовых мутаций](4.20-batched-strict-probes.md).

- [Снимки неизменного дерева в тестах security и architecture](4.20-repository-test-snapshots.md).

- [Безопасная единая доставка блока политики общения](4.20-safe-communication-markers.md).

- [Единое чтение необязательных политик дочки](4.20-optional-child-config.md).

- [Единый выбор файла ещё четырёх необязательных настроек дочки](4.20-optional-child-config-followup.md).

- [Единое извлечение ID из active-work](4.20-active-workitem-key.md).

- [Однократные реальные прогоны вместо повторного сбора](4.20-single-pass-quality-probes.md).

- [Одно разрешение пути файла при разделении коллекции](4.20-single-pass-collection-partition.md).

- [Границы пакетов: измерение фактической поставки](4.20-package-delivery-observability.md).

- [Нейтральная durable запись receipts (Quality → Execution)](4.20-quality-receipt-boundary.md).

- [Вердикт Blueprint без зависимости Execution от Product](4.20-execution-blueprint-verdict.md).

- [Единый детектор дормантных модулей](4.20-inventory-single-source.md).

- [Общее маскирование шума текстовых экстракторов](4.20-surface-maskers.md).

- [Один снимок инвентаря на контрактный файл](4.20-capability-test-snapshot.md).

- [Минимальный lint-профиль без форматтеров движка](4.20-minimal-lint-presenter.md).

- [Диагностика минимальной поставки без исполнения командной сессии](4.20-minimal-session-config.md).

- [Надёжное чтение валидных TOML-зависимостей](4.20-security-valid-toml.md).

- [Линтер без доставки полного анализа архитектуры](4.20-minimal-architecture-declaration.md).

- [Диагностика минимальной поставки без хранилища миграций](4.20-minimal-session-read-budget.md).

- [Однопроходная классификация неопределённости графа](4.20-single-pass-graph-uncertainty.md).

- [Единая сборка URL из сегментов маршрута](4.20-route-path-join.md).

- [Единый расчёт номера строки текстовых экстракторов](4.20-surface-line-numbers.md).

- [Однопроходный подсчёт внешнего покрытия валидаторов](4.20-single-pass-validator-coverage.md).
- [Один поиск первого артефакта пост-релизной петли](4.20-post-release-glob.md).

- [Хук линта при явном выборе пакетов](4.20-subset-lint-hook.md).

- [Компактная поставка: структурное сравнение AST](4.20-compaction-ast-equality.md).

- [Исходная установка для тестов удаления](4.20-uninstall-pristine-fixture.md).

- [Одноразовые замеры длительности fast-шардов в PR](4.20-ci-shard-timing-receipts.md).

- [Детерминированное доказательство контролируемого замедления](4.20-bench-command-jitter.md).

- [Один отпечаток изменённого managed-файла](4.20-drift-single-digest.md).

- [Прозрачный замер минимального профиля без workflow](4.20-minimal-footprint-fixture-isolation.md).

- [Повторное использование результата work-package sequence в тестах](workpackage-readonly-sequence-fixture.md).

- [Один AST для проверки Python-совместимости](4.20-python-compat-single-ast.md).
- [Контролируемый инвентарь вместо повторного полного обхода CLI садовника](4.20-garden-cli-fixture.md).

- [Один разбор AST теста для файловой и функциональной таксономии](4.20-test-taxonomy-single-pass.md).
- [Удаление оставшегося примера WatchContract](4.20-obsolete-watch-example.md).

- [Контролируемая запись соблюдает одну файловую политику](filesystem-write-policy.md).

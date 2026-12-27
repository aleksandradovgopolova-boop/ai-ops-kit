# File Index

Аннотированная карта репозитория для людей и агентов (аналог llms.txt).
Разделы упорядочены от контрактов к инструментам; полный контекст — в `AGENTS.md`.

## Корень

Версия, история, лицензии, видение и roadmap, инструкции для людей и агентов (AGENTS.md/CLAUDE.md),
сборка пакета и вход в контур проверки.

- `.dockerignore`
- `.gitignore`
- `.pre-commit-config.yaml`
- `AGENTS.md`
- `ARCHITECTURE.md` — архитектура кита в одном файле (слои, компоненты, ограничения); читается `test_required_architecture.py`
- `CHANGELOG.md` — релизы 3.38.0 и новее (собирается из `newsfragments/` на релизе); детальная история — `history/DEVELOPMENT-HISTORY.md`
- `CLAUDE.md`
- `CONTRIBUTING.md` / `CONTRIBUTING.en.md` — вклад и DCO для новых коммитов; внешние PR пока не принимаются
- `CONTRIBUTORS.md` — каркас атрибуции; список до переписи истории — только после одобрения юриста (#1643)
- `DCO.txt` — Developer Certificate of Origin 1.1 (текст сертификата)
- `FILE_INDEX.md` — этот файл
- `LICENSE`
- `MIGRATION_GUIDE_4.0.md` — переход на 4.0: снятие плоского слоя `tools/` (warn-минор 3.40 предупреждает заранее)
- `NOTICE.md` — внешние референсы; блок про авторов до переписи истории (открытый вопрос #1643)
- `README.md` — обзор; актуальная витрина «что кит умеет сегодня» — `docs/capability-map.md` (built≠wired честно, генерируется из реестров)
- `SECURITY.md` — модель угроз и границы безопасности кита
- `ROADMAP.md` — направление продукта: четыре горизонта (Сейчас / Следующий результат / Дальше / Later), контракт проверяется `ai_ops_kit/planning/roadmap.py`. История пути — `docs/changelog/roadmap-history.md`
- `VERSION`
- `VISION.md`
- `mkdocs.yml`
- `pyproject.toml`, `setup.py` — дистрибутив (`pip install -e .`); включает `ai_ops_kit`,
  а в wheel — VERSION и 14 корневых каталогов данных внутри пакета (из checkout или sdist).
- `pytest.ini` — маркеры (в т.ч. `slow`) и addopts контура
- `requirements.txt` (рантайм: только pyyaml), `requirements-dev.txt` (pytest/hypothesis/ruff/mypy)

## history/ (архив)

Записи о прошлых состояниях: верны как история, но не описывают поведение текущего main.

- `history/plan-history.yaml` — закрытые работы, уехавшие из активного плана (цели остаются в `planning/plan.yaml` со статусом `achieved`)
- `history/DEVELOPMENT-HISTORY.md` — детальная инженерная история релизов (3.37.0 → 3.20.1, архив),
  вынесена из `CHANGELOG.md`; перенесена из корня (B2), чтобы вход читался за минуту
- `history/MIGRATION_GUIDE.md` — миграция со старой структуры агентов и 1.x→2.0; перенесён из корня
  (#569): описывал дореформенную раскладку и ссылался на снятый в 4.0 слой `tools/`
- `history/RELEASE_NOTES_v1.0.0.md` — заметки первого стабильного релиза v1.0.0 (zip-дистрибуция);
  перенесён из корня (#569): исторический снимок одной версии, текущий мажор — 4.x

## planning/

- `planning/plan.yaml` — delivery plan самого кита: цели (активные совпадают по id с `ROADMAP.md`, достигнутые остаются со статусом `achieved`) и открытая работа. Читается `ai-ops next`; проверяется `delivery_plan.validate` через `validate_product_model`

## scripts/

Единственная точка входа в контур проверки (v3.31.0): построчного чеклиста больше нет.

- `docs/change-briefs/1792-ci-preflight.md` — native needs CI, ранние структурные проверки без второго владельца набора.
- `docs/change-briefs/1799-hook-continuity.md` — ошибки Кита не запрещают доставку сообщения и разрешённую разработку.
- `docs/change-briefs/1792-portable-check-runner.md` — отдельный opt-in CI-пул шести переносимых проверок без изменения маршрутов выпуска.
- `scripts/check-full.sh` — полный контур перед коммитом (~4.5 мин), тот же набор, что в CI
- `scripts/check-fast.sh` — быстрый профиль во время работы (~1 мин, без маркера `slow`)
- `scripts/warn-path-belt.sh` — предупредить об остаточном `.pth`-поясе кита ДО прогона: на такой
  машине «локально всё зелёное» ничего не значит. Только предупреждение, вызывается из обоих контуров

## docs/

Документация для людей: Onboarding (ценность простым языком), Quickstart (+типовые ошибки), Walkthrough (сквозной сценарий), гайд внедрения по ролям, параллельные сессии.

- `docs/index.md` — вход в документацию: с него достижима каждая страница `docs/` (сторож `test_docs_index_coverage.py`); подразделы — `docs/architecture/`, `docs/api/`, `docs/guides/`, `docs/agent-guides/`
- `docs/capability-map.md` — витрина «что кит умеет сегодня»: capability → состояние (built / built≠wired / partial / planned) → как проверить. СГЕНЕРИРОВАНА из реестров и кода (`python3 -m ai_ops_kit.devtools.capability_inventory`), свежесть держит `tests/contracts/test_capability_inventory.py`
- `docs/ONBOARDING.md`
- `docs/QUICKSTART.md`
- `docs/WALKTHROUGH.md`
- `docs/adoption-guide.md`
- `docs/parallel-sessions.md`
- `docs/claude-readonly-contract.md` — #1476: live Claude BLOCKED до квалификации builtin/MCP/plugins/settings; граница офлайн-доказательств и следующий шаг.
- `docs/3.0-design.md` — дизайн 3.0: `ai-ops run` основным путём + сплит на 5 пакетов (план, запуск по явному решению)
- `docs/dogfooding-metrics.md` — чеклист обкатки: как метрики (North Star/baseline) закрываются сами через `/ai-run`
- `docs/research/product-strategy-bb-20261221.md` — актуальная очередь после сравнения с bb, проверенные источники и условия интеграции.
- `docs/change-briefs/1626-pipeline-e2e-dedup.md` — обоснование снятия повторов pipeline-e2e на основном Python готового PR.
- `qualification/CI-PIPELINE-DEDUP-2026-12-21.md` — 488 собранных / 481 реально исполненный повтор в прежнем CI, новый выбор и пределы сравнения.
- `.github/ci-groups/pipeline-e2e.sh` — совместимостная маршрутизация: полный fallback и неизменная изолированная bootstrap-проба.
- `docs/change-briefs/product-plan-bb-20261221.md` — бриф изменения приоритетов без нового runtime.
- `docs/research/product-strategy-20261216.md` — разбор двух рекомендаций, очередь проверяемых сценариев и границы конкурентного пилота.
- `docs/research/verification-entry/README.md` — контракт первого отчёта до установки, переиспользование проверок и границы приёмки; бриф — `CHANGE-BRIEF.md` рядом.
- `qualification/verification-entry/` — фактические offline-наблюдения границ существующих функций и способ повторения, без живых моделей и Git/CLI.
- `docs/research/lightweight-connection/` — решение по лёгкому подключению и бриф, сравнение standalone/minimal/full/внешнего ядра.
- `qualification/lightweight-connection/` — измерения Git-visible/physical/runtime/backup footprint и способ повторения; не first-hour и не benchmark моделей.
- `docs/research/international-entry/` — объяснения RU/EN, воспроизводимое учебное демо, проверка понятности и общий бриф до работы.
- `docs/research/comparative-pilot/README.md` — ограниченный дизайн, исходы/знаменатели/полная стоимость и условия остановки; live не допущен.
- `qualification/comparative-pilot/README.md` — фактические offline-проверки: replay и минимальный семантический корпус.
- `qualification/comparative-pilot/evaluate.py` — офлайн-оценщик записанных попыток; скрытая истина читается отдельно от корпуса исполнителя.
- `docs/change-briefs/comparative-pilot-offline-corpus.md` — бриф офлайн-корпуса до кода; план этим изменением не закрывается.
- `docs/change-briefs/product-plan-refresh-20261216.md` — инварианты актуализации плана без изменения runtime и полевой приёмки.
- `ai_ops_kit/cli/result_audit.py` — экспериментальный внешний отчёт по критериям, без исполнения проекта и независимой приёмки.
- `ai_ops_kit/cli/result_intake.py` — parent-only перенос явно выбранных свежих предложений аудита через существующий intake, без импорта отчёта.
- `docs/change-briefs/1404-external-result-audit.md` — первый срез внешнего отчёта и сохранность проекта.
- `docs/change-briefs/` — заполненные Change Brief'ы, по одному файлу на изменение
- `docs/change-briefs/1759-plan-closeout.md` — отдельное закрытие записи плана после проверенного runtime merge #1762.
- `docs/change-briefs/1759-read-only-setup-preview.md` — ранняя read-only ветка setup, сохранность Git/файлов и cleanup при отмене.
  (`<версия>-<slug>.md`, не перезаписываются); правило и состав — в `README.md` каталога
- `docs/audit-report.md` — ревизия репозитория 2026-08-11: реестр находок с доказательствами, что исправлено, оставшийся долг и решения владельца
- `docs/changelog/roadmap-history.md` — архив пройденного пути (фазы v1.3 → v3.36), заморожен 2026-08-11; направление живёт в `ROADMAP.md`

## manifest/

Центральный манифест пакета: версия, реестры, gates, spec-протокол, миграции.

- `manifest/ai-ops-manifest.yaml`

## registry/

Машиночитаемые реестры — источник истины: агенты, workflow-контракты, провайдеры, модели, среды, инструменты, capability-index, routing-policy, entities (Knowledge Graph).

- `registry/agents.yaml`
- `registry/capability-index.yaml`
- `registry/entities.yaml`
- `registry/models.yaml`
- `registry/product-operating-model.yaml` — **модель продуктового репозитория** (v3.35): 8 контуров
  (класс вопросов, источник истины, сигналы изменения, роль, реконструируемость, ярус достройки),
  12 ролей работы (ссылочная целостность на agents.yaml), 14 типов работы, объявляемые и выводимые
  статусы, 7 состояний артефакта, классы репозитория, ярусы Gap Plan, правила отбора next work
- `registry/communication-policy.yaml` — **Human Communication Layer** (v3.35): контракт
  `UserMessage` (четыре вопроса), три аудитории (default `product`), правила простого языка,
  адаптеры (presenter в коде / скилл / инструкция для CLAUDE.md)
- `registry/providers.yaml`
- `registry/routing-policy.yaml`
- `registry/runtimes.yaml`
- `registry/tracks.yaml` — quality tracks: signal->gates (base_workflow + tracks, v2.32)
- `registry/tools.yaml`
- `registry/workflows.yaml`

## agents/

42 агента по доменам (core/product/engineering/quality/delivery/meta): ревьюеры полного цикла, команда AI-продукта (llm-architect, ai-feature-engineer, ai-red-teamer, ai-evaluator); каждый зарегистрирован в registry/agents.yaml.

- `agents/README.md`
- `agents/core/context-builder.md`
- `agents/core/final-verifier.md`
- `agents/core/implementation-integrator.md`
- `agents/core/intake-classifier.md`
- `agents/core/plan-reviewer.md`
- `agents/core/requirements-writer.md`
- `agents/core/task-planner.md`
- `agents/delivery/documentation-steward.md`
- `agents/delivery/incident-analyst.md`
- `agents/delivery/observability-engineer.md`
- `agents/delivery/release-manager.md`
- `agents/engineering/ai-feature-engineer.md`
- `agents/engineering/data-engineer.md`
- `agents/engineering/devops-engineer.md`
- `agents/engineering/fullstack-developer.md`
- `agents/engineering/llm-architect.md`
- `agents/engineering/solution-architect.md`
- `agents/meta/agent-creator.md`
- `agents/meta/repository-memory-curator.md`
- `agents/meta/workflow-designer.md`
- `agents/product/adoption-manager.md`
- `agents/product/experiment-designer.md`
- `agents/product/product-analyst.md`
- `agents/product/product-manager.md`
- `agents/product/ui-ux-designer.md`
- `agents/product/user-researcher.md`
- `agents/quality/accessibility-reviewer.md`
- `agents/quality/ai-evaluator.md`
- `agents/quality/ai-red-teamer.md`
- `agents/quality/analytics-reviewer.md`
- `agents/quality/architecture-reviewer.md`
- `agents/quality/code-reviewer.md`
- `agents/quality/design-system-reviewer.md`
- `agents/quality/documentation-reviewer.md`
- `agents/quality/observability-reviewer.md`
- `agents/quality/performance-reviewer.md`
- `agents/quality/product-reviewer.md`
- `agents/quality/regression-analyst.md`
- `agents/quality/requirements-reviewer.md`
- `agents/quality/security-reviewer.md`
- `agents/quality/test-engineer.md`
- `agents/quality/ux-reviewer.md`

## quality/

Реестр quality gates: machine-readable контракт с revision-binding; gates полного цикла, включая ai_eval для AI-фич.

- `quality/gates.yaml`

## workflows/

Прозаические сценарии; машиночитаемые контракты — registry/workflows.yaml (MVP + VISUAL/ANALYTICS/INSIGHTS/ADOPTION/AI_FEATURE).

- `workflows/adoption.md`
- `workflows/ai-feature.md`
- `workflows/analytics-instrumentation.md`
- `workflows/architecture-change.md`
- `workflows/bug-fix.md`
- `workflows/database-migration.md`
- `workflows/feature-development.md`
- `workflows/hotfix.md`
- `workflows/incident-resolution.md`
- `workflows/insights.md`
- `workflows/integration-change.md`
- `workflows/refactoring.md`
- `workflows/release.md`
- `workflows/ui-change.md`

## commands/

Команды-точки входа для runtime'ов (ai-start-task, ai-review, ...).

- `commands/engineering/ai-design-solution.md`
- `commands/engineering/ai-fix-bug.md`
- `commands/engineering/ai-refactor.md`
- `commands/maintenance/ai-audit-agents.md`
- `commands/maintenance/ai-create-agent.md`
- `commands/maintenance/ai-update-memory.md`
- `commands/product/ai-create-epic.md`
- `commands/product/ai-create-feature.md`
- `commands/product/ai-design-experiment.md`
- `commands/quality/ai-regression-check.md`
- `commands/quality/ai-release-readiness.md`
- `commands/quality/ai-review.md`
- `commands/task/ai-clarify-task.md`
- `commands/task/ai-discover.md`
- `commands/task/ai-finish-task.md`
- `commands/task/ai-implement.md`
- `commands/task/ai-plan-task.md`
- `commands/task/ai-session-start.md` — session bootstrap новой сессии (v2.22)
- `commands/task/ai-start-task.md`
- `commands/task/ai-run.md` — единый контроллер задачи: route->RunPlan->WorkItem->exec->report (v2.34)
- `commands/task/ai-verify.md`
- `commands/task/ai-worktree.md` — изоляция работы через git worktree (v2.24)

## skills/

Скиллы, поставляемые китом (грузятся раннером из `.claude/skills/`). Реестр — `manifest.skills.shipped`.

- `skills/contradiction-resolution/SKILL.md`
- `skills/decision-support/SKILL.md`
- `skills/e2e-browser-testing/SKILL.md`
- `skills/frontend-design/SKILL.md`
- `skills/product-demo-video/SKILL.md`
- `skills/repo-onboarding/SKILL.md` — первичный онбординг репо -> черновики context/* (v2.22)
- `skills/plain-language-communication/SKILL.md` — правила разговора с владельцем продукта
  (v3.35, НЕ opt-in; источник истины — registry/communication-policy.yaml, форма — presenter)
- `skills/product-session-review/SKILL.md`
- `skills/system-constraint-analysis/SKILL.md`
- `skills/user-documentation/SKILL.md`

## rules/

Правила: core, ai (EvalPolicy, EvalTooling, red-team-checklist), product, engineering, quality + design (чек-листы Nielsen/WCAG/дизайн-системы/адаптивности), research (разбор сессий), thinking (ограничения, противоречия, решения), meta (конвенция авторинга скиллов).

- `rules/ai/CostAndTokenPolicy.md`
- `rules/ai/EvalPolicy.md`
- `rules/ai/EvalTooling.md`
- `rules/ai/ModelRouting.md`
- `rules/ai/ParallelWork.md`
- `rules/ai/PromptInjectionDefense.md`
- `rules/ai/SecretsAndSensitiveData.md`
- `rules/ai/ToolBrokerPolicy.md` — контролируемое исполнение: policy решает, не модель (v2.36)
- `rules/ai/ToolUsage.md`
- `rules/content/demo-video.yaml`
- `rules/ai/red-team-checklist.yaml`
- `rules/core/AIWorkingAgreement.md`
- `rules/core/ContextManagement.md`
- `rules/core/DefinitionOfDone.md`
- `rules/core/DelegationPolicy.md` — культура делегирования разведки сабагенту (v3.17.0)
- `rules/core/EngineeringOperatingModel.md` — операционная гигиена: коммит, ветка (**отставание базы**), окружения, зрелость поставки, **экономическая граница до траты** (v3.19.0–3.21.0, фича закрыта)
- `rules/core/EvidencePolicy.md`
- `rules/core/FreshnessPolicy.md`
- `rules/core/HumanApproval.md`
- `rules/core/ScopeControl.md`
- `rules/core/SessionEconomyPolicy.md` — пороги гигиены контекста сессии + Task Completion Ritual (v3.16.0)
- `rules/core/ProductStatusPolicy.md` — живой статус продукта, читать первым/обновлять на PR (v2.27)
- `rules/core/SourceOfTruth.md`
- `rules/design/accessibility-checklist.yaml`
- `rules/design/design-system-checklist.yaml`
- `rules/design/frontend-design.yaml`
- `rules/design/responsive-baseline.yaml`
- `rules/design/ux-heuristics.yaml`
- `rules/documentation/user-docs.yaml`
- `rules/engineering/APICompatibility.md`
- `rules/engineering/Architecture.md`
- `rules/engineering/CodeStyle.md`
- `rules/engineering/DatabaseChanges.md`
- `rules/engineering/DependencyPolicy.md`
- `rules/engineering/ConcurrencyAwareness.md` — осознание параллельной работы, preflight коллизий (v2.28)
- `rules/engineering/ErrorHandling.md`
- `rules/engineering/EventNamingConvention.md` — единое имя события во всех слоях (v2.29)
- `rules/meta/repo-onboarding.yaml` — чек-лист онбординга репозитория (v2.22)
- `rules/meta/skill-authoring.yaml`
- `rules/product/MeasurementBaseline.md`
- `rules/research/session-review.yaml`
- `rules/thinking/constraint-analysis.yaml`
- `rules/thinking/contradiction-resolution.yaml`
- `rules/thinking/decision-support.yaml`
- `rules/quality/AccessibilityBaseline.md`
- `rules/quality/code-review-etiquette.yaml`
- `rules/quality/deploy-readiness.yaml` — чек-лист готовности поставки для гейта `deploy_readiness` (v3.20.0)
- `rules/quality/e2e-baseline.yaml`
- `rules/quality/PerformanceBudget.md`
- `rules/quality/QualityGates.md`
- `rules/quality/ReviewPolicy.md`
- `rules/quality/SecurityBaseline.md`
- `rules/quality/TestingStrategy.md`

## templates/

Шаблоны артефактов полного цикла: task, engineering, product (включая adoption-набор), quality (включая AIFeatureEvalPlan), documentation, discovery, ux, analytics, release, monitoring, blueprint, ci.

- `templates/analytics/DashboardSpec.md`
- `templates/analytics/EventSchema.md`
- `templates/analytics/TrackingPlan.md`
- `templates/blueprint/FeatureBlueprint.lean.yaml`
- `templates/blueprint/FeatureBlueprint.yaml`
- `templates/planning/ROADMAP.md`, `templates/planning/plan.yaml` — контур планирования для child (v3.35)
- `templates/runtime/claude-communication.md` — адаптер политики коммуникации для CLAUDE.md (v3.35)
- `templates/runtime/team-session.md`, `templates/runtime/team_hook.py` — общий канон и bootstrap экспериментального проектного подключения Claude/Codex (#1434)
- `ai_ops_kit/lifecycle/session_read_budget.py` — единый прерываемый read-only бюджет hook (POSIX и Windows), без исполнительного контура
- `ai_ops_kit/lifecycle/project_session_config.py` — read-only контракт подключения командных hook, диагностика минимальной поставки
- `ai_ops_kit/lifecycle/project_session.py` — привязка постановки, checkout и наблюдаемого запуска; локальное подтверждение не заменяет CI
- `ai_ops_kit/cli/project_session.py`, `installer/team_setup.py` — lifecycle hooks, явный initial intake текущего Codex-агента и доставка ограниченных блоков/собственных hook-записей
- `docs/change-briefs/1434-user-turn-continuation.md` — новый пользовательский ход в подтверждённом native handoff; приватные квитанции и инвалидация устаревших проверок.
- `docs/change-briefs/1434-interactive-session.md` — интерактивный controller-путь, границы приёмки, защита от повторов и безграничного ожидания.
- `ai_ops_kit/cli/project_session_completion.py` — bounded finalize/reconcile открытого агента через существующие проверки и scoped независимые вердикты.
- `docs/change-briefs/1434-codex-native-agent-handoff.md` — автономное продолжение review в открытой сессии без второго Codex CLI.
- `ai_ops_kit/lifecycle/session_migration.py`, `ai_ops_kit/lifecycle/session_migration_store.py`, `ai_ops_kit/cli/project_session_migrate.py` — experimental capture/preview/CAS apply/rollback pending-state без исполнения задач.
- `docs/agent-guides/session-state-migration.md` — приватные snapshots, границы переноса, согласованное окно и восстановление после прерывания.
- `templates/ci/ai-ops-record.yml` — CI-нетто автонакопления срезов эффекта (v2.30)
- `templates/ci/ai-ops-validate.yml` — child-CI валидации: пин kit = installed_version, без protected-трения (v2.35)
- `templates/ci/ai-ops-update.yml`
- `templates/decisions/DecisionEpisode.md`
- `templates/decisions/OneWayDoorBrief.md`
- `templates/decisions/OutcomeReview.md`
- `templates/discovery/AssumptionTest.md`
- `templates/discovery/Hypotheses.md`
- `templates/discovery/JTBD.md`
- `templates/discovery/OpportunitySolutionTree.md`
- `templates/discovery/Personas.md`
- `templates/discovery/ProblemStatement.md`
- `templates/discovery/UserResearchPlan.md`
- `templates/documentation/FAQ.md`
- `templates/documentation/InAppContent.md`
- `templates/documentation/ReleaseNotes.md`
- `templates/documentation/Runbook.md`
- `templates/documentation/UserGuide.md`
- `templates/documentation/WhatsNew.md`
- `templates/engineering/ADR.md`
- `templates/engineering/AIFeatureSpec.md`
- `templates/engineering/APIContract.md`
- `templates/engineering/DataMigrationPlan.md`
- `templates/engineering/IntegrationContract.md`
- `templates/engineering/SolutionDesign.md`
- `templates/meta/AgentTemplate.md`
- `templates/monitoring/MonitoringSpec.md`
- `templates/product/AdoptionPlan.md`
- `templates/product/Epic.md`
- `templates/product/Experiment.md`
- `templates/product/ExperimentReadout.md`
- `templates/product/Feature.md`
- `templates/product/FeedbackLoop.md`
- `templates/product/LaunchPlan.md`
- `templates/product/PostLaunchReview.md`
- `templates/product/ProductAnalyticsPlan.md`
- `templates/product/UserStory.md`
- `templates/quality/AIFeatureEvalPlan.md`
- `templates/quality/CodeReview.md`
- `templates/quality/GoldenDataset.md`
- `templates/quality/RedTeamReport.md`
- `templates/quality/ReleaseChecklist.md`
- `templates/quality/SecurityReview.md`
- `templates/quality/TestPlan.md`
- `templates/quality/TestReport.md`
- `templates/quality/VerificationEvidence.md`
- `templates/release/FeatureFlag.md`
- `templates/release/ReleaseNotes.md`
- `templates/release/RollbackStrategy.md`
- `templates/release/RolloutPlan.md`
- `templates/runtime/runtime-binding.example.yaml` — child объявляет, чем закрывает контракт persistent-agent-runtime (v2.21)
- `templates/task/Retrospective.md`
- `templates/task/TaskBrief.md`
- `templates/task/TaskContext.md`
- `templates/task/TaskHandoff.md`
- `templates/task/TaskPlan.md`
- `templates/task/TaskResult.md`
- `templates/task/TaskState.md`
- `templates/ux/DesignReview.md`
- `templates/ux/ScreenStates.md`
- `templates/ux/UXFlow.md`

## context/

Карта знаний о продукте/системе/команде; источники истины DesignSystem.md и MetricCatalog.md — заполняются в child-репозитории.

> **Тёзки по имени, разные смыслы** (решение `ep-2026-09-17-one-directory-per-meaning` — НЕ дубли, а размежёванные роли): `context/` (здесь) — прозаический контекст/шаблон; `.ai/project/context/` — фактический managed-слой контекста кита-как-родителя (now-снимок, PRODUCT_PASSPORT); `ai_ops_kit/context/` — КОД context-движка (Python-пакет), не контент.

- `context/README.md`
- `context/now.md`
- `context/product/BusinessRules.md`
- `context/product/DesignSystem.md`
- `context/product/MetricCatalog.md`
- `context/product/ProductMetrics.md`
- `context/product/ProductOverview.md`
- `context/product/ProductStatus.md` — живой статус готовности: что реально в проде (v2.27)
- `context/product/UsersAndRoles.md`
- `context/system/DataMap.md`
- `context/system/IntegrationMap.md`
- `context/system/RepositoryMap.md`
- `context/system/SystemOverview.md`
- `context/team/DevelopmentProcess.md`
- `context/team/Glossary.md`
- `context/team/OwnershipMap.md`

## runtime/

Спецификация постоянного агента-ассистента (Robin), runtime-агностичная (v2.21). Кит даёт контракт+спеку+валидатор; привязка к конкретному рантайму — на уровне child.

- `runtime/robin/ROBIN.md` — спека Робина (read-mostly, память curated/staged→promoted, audit-log, kill-switch, когда внедрять)
- `runtime/robin/duties.example.yaml` — пример декларативных обязанностей (проверяется validate_duties.py)

## knowledge/

Knowledge Integrity (v2.9): claims — утверждения документации о коде, проверяемые детерминированно (validate_claims.py). В child claims живут в `.ai/project/knowledge/`.

- `knowledge/claims.yaml`

## decisions/

Decision Intelligence (v2.10): реестр решений — принципы (способ мышления), эпизоды, исходы; recommendation-first + one-way-door. В child живёт в `.ai/project/decisions/`.

> **Тёзка:** `decisions/` — решения САМОГО кита (ADR-* + registry: dp-*/ep-*); `.research/decisions/` — это иное: DecisionPackage-ы research (DP-*, `research.decision-package`), отдельный namespace research (см. `ep-2026-09-17-one-directory-per-meaning`).

- `decisions/registry.yaml`
- `decisions/adr/` — ArchitectureDecision-записи (ADR-*.yaml), проверяются `adr_registry.py`

## product-learning/

FeatureLearning (v3.3.0): DecisionPackage -> гипотеза -> проверка -> verdict -> learnings -> ADR/бэклог.
Схема — `schemas/feature-learning.schema.json`.

- `product-learning/FL-001.yaml`
- `product-learning/FL-002.yaml`
- `product-learning/FL-003.yaml`

## regression-corpus/

Regression Corpus + Failure Taxonomy (v3.5.0): по кейсу на слой отказа — что сломалось, чем ловится,
чтобы класс дефекта не вернулся молча.

- `regression-corpus/RC-001.yaml` … `RC-004.yaml`

## governance/

Границы данных и безопасность: что можно/нельзя хранить и передавать внешним моделям; постура безопасности (карта по 13 областям, security-posture.yaml) и политики (security-policies.md).

- `governance/information-boundaries.md`
- `governance/security-policies.md`
- `governance/security-posture.yaml`

## memory/

Repository memory: decisions/patterns/incidents/known-issues/lessons-learned; пополняется стадией memory-capture (см. memory/README.md).

- `memory/README.md`
- `memory/decisions/README.md`
- `memory/incidents/README.md`
- `memory/known-issues/README.md`
- `memory/lessons-learned/2026-07-09-first-child-run-insights.md`
- `memory/lessons-learned/2026-07-09-routing-unaware-of-new-workflows.md`
- `memory/lessons-learned/README.md`
- `memory/patterns/README.md`

## evaluations/

Стандарт eval-кейсов; кейсы агентов — в evaluations/agents/ (проверяет CI-гейт).

- `evaluations/AgentEvaluationCase.md`
- `evaluations/README.md`
- `evaluations/WorkflowEvaluationCase.md`
- `evaluations/agents/README.md`
- `evaluations/agents/accessibility-reviewer.md`
- `evaluations/agents/adoption-manager.md`
- `evaluations/agents/agent-creator.md`
- `evaluations/agents/ai-evaluator.md`
- `evaluations/agents/ai-feature-engineer.md`
- `evaluations/agents/ai-red-teamer.md`
- `evaluations/agents/analytics-reviewer.md`
- `evaluations/agents/architecture-reviewer.md`
- `evaluations/agents/code-reviewer.md`
- `evaluations/agents/context-builder.md`
- `evaluations/agents/data-engineer.md`
- `evaluations/agents/design-system-reviewer.md`
- `evaluations/agents/devops-engineer.md`
- `evaluations/agents/documentation-reviewer.md`
- `evaluations/agents/documentation-steward.md`
- `evaluations/agents/experiment-designer.md`
- `evaluations/agents/final-verifier.md`
- `evaluations/agents/fullstack-developer.md`
- `evaluations/agents/implementation-integrator.md`
- `evaluations/agents/incident-analyst.md`
- `evaluations/agents/intake-classifier.md`
- `evaluations/agents/llm-architect.md`
- `evaluations/agents/observability-engineer.md`
- `evaluations/agents/observability-reviewer.md`
- `evaluations/agents/performance-reviewer.md`
- `evaluations/agents/plan-reviewer.md`
- `evaluations/agents/product-analyst.md`
- `evaluations/agents/product-manager.md`
- `evaluations/agents/product-reviewer.md`
- `evaluations/agents/regression-analyst.md`
- `evaluations/agents/release-manager.md`
- `evaluations/agents/repository-memory-curator.md`
- `evaluations/agents/requirements-reviewer.md`
- `evaluations/agents/requirements-writer.md`
- `evaluations/agents/security-reviewer.md`
- `evaluations/agents/solution-architect.md`
- `evaluations/agents/task-planner.md`
- `evaluations/agents/test-engineer.md`
- `evaluations/agents/ui-ux-designer.md`
- `evaluations/agents/user-researcher.md`
- `evaluations/agents/ux-reviewer.md`
- `evaluations/agents/workflow-designer.md`

## presets/

Декларативные наборы агентов по id (core, software-product, product-discovery, product-adoption, ai-product, data-and-integrations).

- `presets/ai-product.yaml`
- `presets/core.yaml`
- `presets/data-and-integrations.yaml`
- `presets/product-adoption.yaml`
- `presets/product-discovery.yaml`
- `presets/software-product.yaml`

## schemas/

JSON Schema публичных контрактов: gate-result, route-decision, child-config, feature-blueprint, knowledge-graph, product-health, update-result и др.

- `schemas/active-work.schema.json` — реестр активных работ, conflict forecast (v2.22)
- `schemas/capability-entry.schema.json`
- `schemas/child-config.schema.json`
- `schemas/decision-package.schema.json` — research: выходной пакет для принятия решения (research.decision-package, DP-*)
- `schemas/decisions-registry.schema.json`
- `schemas/event-catalog.schema.json` — единый каталог имён событий (v2.29)
- `schemas/feature-blueprint.schema.json`
- `schemas/gate-evidence.schema.json`
- `schemas/gate-result.schema.json`
- `schemas/knowledge-graph.schema.json`
- `schemas/package-manifest.schema.json`
- `schemas/product-health.schema.json`
- `schemas/provenance.schema.json`
- `schemas/provider-entry.schema.json`
- `schemas/registry-entity.schema.json`
- `schemas/research-request.schema.json` — research: входной контракт, decision-first (research.request, RR-*)
- `schemas/research-evidence.schema.json` — research: единица знания с provenance и freshness (research.evidence, EV-*)
- `schemas/reviewer-result.schema.json` — структурный вердикт ревьюера (источник истины, v2.33)
- `schemas/repository-profile.schema.json` — профиль репозитория: стек+команды (v2.41)
- `schemas/run-plan.schema.json` — RunPlan: base_workflow + tracks + агрегированные гейты (v2.32)
- `schemas/route-decision.schema.json`
- `schemas/runtime-entry.schema.json`
- `schemas/update-result.schema.json`
- `schemas/workflow.schema.json`
- `schemas/workitem.schema.json`

## research/

Bounded context «Research» (extractable module): контракты ResearchRequest → Evidence → DecisionPackage, правила изоляции, layout `.research/` для child, roadmap выделения в research-center.

- `research/README.md`
- `research/ACCEPTANCE.md` — acceptance criteria Research v0.2 (12 критериев, все закрыты; зафиксировано 2026-07-23)
- `research/writer-preflight.md` — чек-лист writer'а перед ревью (из накопленных judge-находок; цель — один раунд)

## security/

Уровни разрешений и boundary-модель managed/project/custom.

- `security/boundary-model.md`
- `security/permission-levels.yaml`

## config/

Конфигурации по умолчанию: model-routing, quality-gates, protected-paths, tool-permissions.

- `config/agents.yaml`
- `config/model-routing.yaml`
- `config/protected-paths.yaml`
- `config/session-economy.yaml`
- `config/tool-permissions.yaml`

## openspec/

Интеграция OpenSpec (включена по умолчанию, opt-out): change-template, extension-схемы.

- `openspec/README.md`
- `openspec/change-template/README.md`
- `openspec/change-template/change.yaml`
- `openspec/change-template/checklists/.gitkeep`
- `openspec/change-template/decisions/.gitkeep`
- `openspec/change-template/design.md`
- `openspec/change-template/evidence/.gitkeep`
- `openspec/change-template/execution/README.md`
- `openspec/change-template/gates/.gitkeep`
- `openspec/change-template/learning/LearningPatch.md`
- `openspec/change-template/proposal.md`
- `openspec/change-template/requirements.md`
- `openspec/change-template/specs/example-capability/spec.md`
- `openspec/change-template/tasks.md`
- `openspec/change-template/verification.md`
- `openspec/schemas/product/schema.yaml`
- `openspec/schemas/research/schema.yaml`

## plugin/, .claude-plugin/

Кит как плагин Claude Code: `plugin/commands/`, `plugin/skills/` (копия скилла `ai-ops`) и
манифесты `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`.

## standards/

Конституции, которые кит несёт в дочку: `standards/architecture/`, `standards/product/`,
`standards/uiux/`, `standards/feature-registry/` — правила (`rules.yaml`), проза и скрипты проверки.

## features/, findings/, dashboard/, newsfragments/

- `features/<id>/` — рабочие пакеты фич самого кита (blueprint + delivery)
- `findings/from-children/` — наблюдения, пришедшие из дочек
- `dashboard/` — пульт состояния кита: `index.html` + `data.json` (собирает `build_data.py`)
- `newsfragments/` — очередь заявлений в CHANGELOG (towncrier); правила — `newsfragments/README.md`

## ai_ops_kit/

**Код движка.** 19 пакетов (package_ceiling, AGENTS.md). Плоский слой `tools/` снят в 4.0:
точки входа пакетные (`python3 -m ai_ops_kit.<pkg>.<mod>`, PYTHONPATH=.ai/managed), импорт —
`from ai_ops_kit.<pkg> import <mod>` (см. MIGRATION_GUIDE_4.0.md). Аннотации отдельных модулей —
ниже, в разделе «Аннотации модулей ai_ops_kit/».

Импорты внутри пакета — пакетные; `ai_ops_kit` импортируется с одним корнем на `sys.path`, как после `pip install` (`tests/unit/test_package_importable.py`, v3.33.0).

Правила границ проверяет `tests/unit/test_package_surface.py`: каждый модуль ровно в одном пакете,
модулей вне пакетов нет, dev-only не лежит в продуктовом пакете.

- `ai_ops_kit/shared/` — общий фундамент: `_bootstrap` (кладёт корень в `sys.path`; единственный
  модуль, оставшийся плоским — переезд дал бы цикл), `contracts` (TypedDict), `project_detector`,
  `generate_artifacts`, `generate_runtime`, `gitio`, `budget`, `ai_route` (маршрутизация; канон
  после K5, шим — `engine/ai_route`), `path_hygiene` (остаточный `.pth`-пояс кита в
  site-packages: `doctor` блокирует и говорит, чем удалять)
- `ai_ops_kit/context/` — сборка контекста: `context_compiler`, `context_engine`, `context_hybrid`,
  `context_retrieval`, `context_shadow`, `context_promotion_gate`, `context_cost` (стоимость, политика источников и измерения), `repo_graph`,
  `semantic_lite`, `js_imports` (импорты JS/TS синтаксическим деревом — опционально, с fallback на regex, #1408)
- `ai_ops_kit/engine/` — исполнение: `ai_ops_run` (+`ai_ops_run_{exec,lifecycle,print,reporting}`),
  `execution_pipeline` (+`pipeline_*`), `tool_broker`, `tool_loop`, `worktree`, `run_context`,
  `run_plan`, `run_handoff`, `acceptance_verify`, `atomic_planner`, `workpackage_executor`,
  `sequence_{plan,aggregate}`, `parallel_{planner,executor,live}`
- `ai_ops_kit/gates/` — гейты и допуск: `gate_executor`, `gate_policy`,
  `preflight`, `economic_preflight`, `concurrency_preflight`, `evidence_collector`,
  `regression_evidence`, `verification_tiers`, `spec_levels`, `invariants`, `approvals`
- `ai_ops_kit/providers/` — модели и деньги: `orchestrator` (+`_http`/`_providers`/`_usage`),
  `model_router`, `provider_endpoints`, `usage_ledger`, `cost_account`, `cost_method`
- `ai_ops_kit/lifecycle/` — состояние работы: `lifecycle_intent`, `workitem`, `work_view`,
  `active_work` (+`work_claims`/`work_reconcile` — носитель заявок и сверка), `run_report`,
  `merge_memory`, `role_handoff`, `attention_bus`
- `ai_ops_kit/planning/staleness.py` — две проверки на ПРОТУХАНИЕ: описание ссылается на то, чего нет, и план отстал от истории (14.08.2026)
- `ai_ops_kit/planning/` — контур Planning & Execution модели продуктового репозитория (v3.35):
  `contours` (состояние контуров + связность изменения с источниками истины; `unknown != not_changed`),
  `delivery_plan` (+`plan_model`/`plan_validate`; `planning/plan.yaml`, вывод статуса из графа/гейтов/активной работы),
  `roadmap` (контракт четырёх горизонтов + связь целей с планом),
  `next_work` (четыре вопроса: где мы / что идёт / что блокирует / что взять следующим),
  `repo_audit` (первый сценарий: DISCOVER -> CLASSIFY -> RECONSTRUCT -> AUDIT -> ASK с provenance)
- `ai_ops_kit/intelligence/` — продуктовая аналитика, кольцо Intelligence: `product_health`,
  `effect_metrics`, `evolution_triggers`, `nightly_{collectors,review,schedule}` (ночной прогон),
  `knowledge_graph`, `outcome_analytics`. Слой ВЫШЕ ядра — ядро от них зависеть не вправе (v3.33.2)
- `ai_ops_kit/delivery/` — доставка наружу: `pr_open`, `review_branch`
- `ai_ops_kit/engops/` — инженерная операционная модель: `commit_policy`, `branch_policy`,
  `environment_map`, `deploy_readiness`, `architecture_baseline`, `engineering_advisor`,
  `delegation_advisor`, `session_{boundary,guardrails,telemetry,telemetry_provider}`
- `ai_ops_kit/security/` — `security_scan`, `security_pack`, `security_enforcement`,
  `security_review_cascade`, `data_classification`, `seam_scan`
- `ai_ops_kit/ui/` — `storybook_adapter`, `storybook_query`, `ui_evidence_collect`, `ui_readiness`,
  `presenter` (+`presenter_formatters`/`presenter_report_formatters`; Human Communication Layer
  v3.35: контракт `UserMessage` и три аудитории; наружу выходит смысл, а не внутреннее состояние)
- `ai_ops_kit/cli/` — точка входа UX: `ai_ops_cli` (+слой команд
  `ai_ops_cli_{commands,intents,lifecycle,product,report}`), `entry`, `human_help`
- `ai_ops_kit/devtools/` — инструменты разработки САМОГО кита, в child-репозиторий НЕ едут
  (состав — зеркало `installer.DEV_ONLY_TOOLS`): `bench_lite`, `bench_performance` (+`perf_gate` — гейт скорости и памяти #1409), `coverage_binding` (привязка покрытия к исходникам для CRAP #1387), `changelog_gen`,
  `kit_observability`, `model_comparison`, `mutation_probe`, `qual_run`; `decision_eval`, `decision_capture`, `decision_llm_capture` и `decision_model_experiment` — offline-сравнение bounded decisions
  и экспериментальный живой Jev capture (#1247 / #1253), без production-проводки
- `ai_ops_kit/checks/` — проверки-контракты артефактов и результатов: `feature_blueprint`,
  `requirements_artifact`, `plan_artifact`, `spec_artifact`, `acceptance_result`, `reviewer_result`,
  `cross_artifacts`, `run_handoff`, `context_bundle`, `adr_registry`, `architecture_decision`,
  `feature_decision`, `capability_policy`, `quality_attributes`, `memory_governance`, `environment_map`
- `ai_ops_kit/governance/` — governance-контур: `policy_engine`, `decision_boundary`, `decision_log`,
  `enforcement`, `human_override`, `override_learning`
- `ai_ops_kit/kernel/` — `ports` (порты ядра: контракты зависимостей между кольцами)
- `ai_ops_kit/integrations/` — внешние интеграции: `github`

## validation/

Валидаторы — запускаются из pytest (`tests/unit/test_validator_runtime_contract.py` гоняет каждый
из копии репозитория) и в CI, все должны быть PASS (см. AGENTS.md). Пакет `ai_ops_kit/validation/`;
тела селфтестов вынесены в `tests/`.

- `ai_ops_kit/validation/validate_layering.py` — направления зависимостей между пакетами `ai_ops_kit/*`: граф импортов по AST против `packages/layering.yaml` (v3.32.0)
- `ai_ops_kit/validation/_bootstrap.py` — sys.path для запускаемых `validation/*.py`; тёзка `ai_ops_kit/shared/_bootstrap.py` вынужденно: `sys.path[0]` — каталог самого скрипта (v3.31.0)
- `ai_ops_kit/validation/ai_capability_selftest.py`
- `ai_ops_kit/validation/ai_managed_checksums.py`
- `ai_ops_kit/validation/validate_agent_evals.py`
- `ai_ops_kit/validation/validate_agents_checklist.py`
- `ai_ops_kit/validation/validate_ai_first_config.py`
- `ai_ops_kit/validation/validate_ai_first_providers.py`
- `ai_ops_kit/validation/validate_ai_first_registry.py`
- `ai_ops_kit/validation/validate_ai_first_workflows.py`
- `ai_ops_kit/validation/validate_ai_ops_child.py`
- `ai_ops_kit/validation/validate_claims.py`
- `ai_ops_kit/validation/validate_cross_artifacts.py`
- `ai_ops_kit/validation/validate_decisions.py`
- `ai_ops_kit/validation/validate_engops_policy.py` — связность порогов EngOps + паритет «правило ↔ DEFAULTS кода» (v3.19.0)
- `ai_ops_kit/validation/validate_event_catalog.py` — согласованность имён событий, drift-скан (v2.29)
- `ai_ops_kit/validation/validate_duties.py` — обязанности постоянного агента Robin (v2.21)
- `ai_ops_kit/validation/validate_feature_blueprint.py`
- `ai_ops_kit/validation/validate_freshness.py`
- `ai_ops_kit/validation/validate_research_artifacts.py` — research-модуль: схемы + связи RR→EV→DP + freshness + quote-конвенция (CI)
- `ai_ops_kit/validation/validate_knowledge_graph.py`
- `ai_ops_kit/validation/validate_openspec_change.py`
- `ai_ops_kit/validation/validate_phantom_completion.py` — сторож фантомных отметок: `[x]` в плане задачи или критериях приёмки без ссылки на существующий код/тест краснеет; непрочитанный источник — unverified (#1404)
- `ai_ops_kit/validation/validate_presets.py`
- `ai_ops_kit/validation/validate_references.py`
- `ai_ops_kit/validation/validate_product_objects.py` — четыре управляющих объекта продукта: утверждение называет основание, решение имеет альтернативы и условие пересмотра, baseline — дату и источник, readout сверяется с контрактом (2026-08-14)
- `ai_ops_kit/validation/validate_mutation_probes.py` — реестр охранных проверок: образец охраны обязан существовать РОВНО один раз, иначе проба молча ничего не проверяет (2026-08-14)
- `ai_ops_kit/validation/validate_acceptance_result.py` — вердикт сверки критериев приёмки: вердикт по КАЖДОМУ критерию, `met` требует цитаты и источника (B2-14, 2026-08-14)
- `ai_ops_kit/validation/validate_reviewer_result.py` — структурный результат ревьюера (v2.33)
- `ai_ops_kit/validation/validate_security_posture.py`
- `ai_ops_kit/validation/validate_stale_gates.py`
- `ai_ops_kit/validation/validate_workflow_gates.py`

## Аннотации модулей ai_ops_kit/

**Плоский слой `tools/` снят в 4.0 — код целиком под `ai_ops_kit/` (см. раздел выше).** Аннотации
ниже описывают сами модули по их пакетным путям.

Генераторы (runtime-команды, артефакты по blueprint), sequential-оркестратор, gate executor (исполнение и блокировка quality gates), Product Health, run_report (оценка прогона + история срезов), effect_metrics (метрики эффекта).

- `ai_ops_kit/intelligence/effect_metrics.py`
- `ai_ops_kit/gates/gate_executor.py`
- `ai_ops_kit/shared/generate_artifacts.py`
- `ai_ops_kit/shared/generate_runtime.py`
- `ai_ops_kit/providers/orchestrator.py` — провайдеры (mock/anthropic/openai-compatible) + **first-class `claude-cli`** (`make_claude_cli_provider`: локальный `claude -p` read-only как сильный writer, без ключа, v3.9.0)
- `ai_ops_kit/intelligence/product_health.py`
- `ai_ops_kit/engine/run_plan.py` — построение RunPlan (base_workflow + tracks -> gates), validate (v2.32)
- `ai_ops_kit/lifecycle/run_report.py`
- `ai_ops_kit/engine/ai_ops_run.py` — единый контроллер `ai-ops run` (v2.34); complexity-routing консумирует writer_tier -> strong-executor=claude-cli (v3.9.0)
- `ai_ops_kit/providers/model_router.py` — provider-neutral resolver роль->cheapest-qualified + **complexity-aware `writer_tier`** (класс задачи -> сильный/дешёвый writer, v3.9.0)
- `ai_ops_kit/engops/commit_policy.py` — CommitContract: смешение зон кит/продукт, артефакты прогонов, запрещённые файлы, секрет в сообщении, protected_paths без approval (v3.19.0)
- `ai_ops_kit/engops/branch_policy.py` — BranchContract: защищённые ветки (доставка только PR), имя ветки прогона, **отставание базы** и рассинхрон базы с upstream; unavailable != 0 (v3.19.0)
- `ai_ops_kit/checks/code_duplication.py` — ядро поиска структурных дублей функций (CODE-003): одно для ратчета кита, онбординга и проверки проекта; база заморозки, охват языков (#827, #1512)
- `ai_ops_kit/validation/validate_code_duplication.py` — дубли функций В ПРОЕКТЕ: новая группа сверх `.ai/project/code-duplication-baseline.yaml`, без Python — «не проверяется»; шаг child-CI advisory (#1512)
- `ai_ops_kit/checks/phantom_completion.py` — логика сторожа фантомных отметок о выполнении: доказательство = ссылка на существующий файл (`путь::имя`), вердикты clean/phantom/unverified/not_applicable (#1404)
- `ai_ops_kit/checks/environment_map.py` — read-only карта окружений: объявлено vs обнаружено (CI environment, .env.<name>); detected_not_declared/declared_not_detected; секреты ТОЛЬКО именами (v3.20.0)
- `ai_ops_kit/gates/deploy_readiness.py` — честная зрелость поставки absent/configured/runnable/verified; без объявленного отката verified недостижим; платформенная поставка = путь вне репозитория (v3.20.0)
- `ai_ops_kit/gates/economic_preflight.py` — граница расхода ДО tool loop: оценка по истории usage_ledger против лимитов RunPlan; решение по худшему прогону; нет истории = unavailable, не ноль (v3.21.0)
- `ai_ops_kit/providers/provider_endpoints.py` — map провайдер->endpoint+key_env для openai-compatible (v3.7.12)
- `ai_ops_kit/engine/parallel_live.py` — **concurrent parallel-2**: отдельный клон на пакет + governed fan-in (`run_live_concurrent`; доказан live, v3.8)
- `ai_ops_kit/engine/parallel_executor.py` — bounded parallel-2 executor поверх decision-слоя (v3.7.1)
- `ai_ops_kit/engine/parallel_planner.py` — планирование параллельных пакетов (disjoint-scope)
- `ai_ops_kit/security/security_review_cascade.py` — асимметричный fail-closed security-судья (detector->verifier->reducer); experimental/qualification-only, НЕ в strict-path (v3.8.4)
- `ai_ops_kit/shared/child_config.py` — единое чтение необязательных настроек и архитектурных зон дочки
- `ai_ops_kit/shared/budget.py` — execution budget: потолок вызовов модели (v2.38)
- `ai_ops_kit/shared/project_detector.py` — детект стека -> RepositoryProfile (build/lint/test команды, v2.41)
- `ai_ops_kit/gates/evidence_collector.py` — stack-aware сбор evidence: гоняет команды профиля через Broker -> gate implementation_verification (v2.44)
- `ai_ops_kit/validation/validate_package_boundaries.py` — границы 5 пакетов 3.0: DAG зависимостей + непересечение + резолв include (v2.46, срез 0)
- `ai_ops_kit/validation/validate_standalone_engine.py` — доказывает самодостаточность движка: строит managed из managed_set и гоняет `ai-ops run` из `.ai/managed/` отдельным процессом без parent-клона (v2.82)
- `ai_ops_kit/validation/validate_qualification.py` — согласованность пакета живых сценариев (форма, task_type из workflows, известные флаги, матрица ОС/стеков) (v2.84)
- `ai_ops_kit/validation/validate_requirements_artifact.py` — структура артефакта требований (testable requirements + acceptance scenarios) -> evidence гейта requirements (v2.86)
- `ai_ops_kit/validation/validate_plan_artifact.py` — структура плана (work_packages + dependencies + write_scope) -> evidence гейта plan_readiness (v2.86)
- `ai_ops_kit/validation/validate_spec_artifact.py` — форма spec-change + рендер в OpenSpec-markdown; движок валидирует реальным `openspec` CLI -> evidence гейта specification (v2.89)
- `ai_ops_kit/validation/validate_container_assets.py` — стережёт jail-флаги контейнера (read-only/cap-drop/лимиты/non-root) от регресса (v2.90)
- `containers/Dockerfile` — эталонный образ изолированного рантайма движка (non-root, python+node+openspec) (v2.90)
- `containers/run-sandboxed.sh` — запуск движка в jail'е: read-only root + writable только worktree + лимиты + cap-drop (v2.90, P0.2)
- `docs/container-isolation.md` — два слоя изоляции (брокер + контейнер), что enforce'ит jail, как запускать, честная граница по сети (v2.90)
- `qualification/scenarios.yaml` — 5 канонических live-сценариев квалификации движка + матрица ОС/стеков (v2.84)
- `docs/qualification-runbook.md` — как прогнать живую квалификацию на реальном child (env, команды, чтение отчёта, матрица) (v2.84)
- `packages/<name>/package.yaml` — декларации границ 5 пакетов 3.0 (файл→пакет), без переноса файлов (v2.46)
- `packages/layering.yaml` — слои пакетов `ai_ops_kit/*` и допустимые направления зависимостей; замер циклов и то, что сегодня непроверяемо (v3.32.0)
- `ai_ops_kit/engine/tool_broker.py` — Tool Broker + Policy Engine: модель предлагает, политика решает (v2.36)
- `ai_ops_kit/engine/tool_loop.py` — tool-calling петля: proposer → Policy → Broker → Evidence → контекст (механика, v2.42); + независимый ревьюер `make_reviewer_proposer`/`run_review` под read-only (writer ≠ judge, v2.83)
- `ai_ops_kit/devtools/jsts_import_compare.py` — замер: импорты JS/TS регулярным выражением против синтаксического дерева (dev-only, #1408; итоги — `docs/evidence/1408-jsts-ast/`)
- `ai_ops_kit/devtools/storage_spike.py` — замер пределов хранилища состояния: конкурентная дозапись JSONL, поиск по истории, рост истории в git, опорная точка SQLite (dev-only, #1415; итоги и триггеры перехода — `docs/evidence/1415-storage-spike/`)
- `ai_ops_kit/devtools/workflow_contexts.py` — workflow GitHub: контекст на уровне workflow/job, где он недоступен, — GitHub отвергает файл целиком (dev-only, #1409)
- `ai_ops_kit/devtools/mutation_probe.py` — прогон мутационных проб: снятие охраны обязано ронять названный тест (dev-only, 2026-08-14)
- `docs/change-briefs/1482-mutation-executed-test.md` — mutation kill требует выполненного падающего test call; ошибки запуска не засчитываются.
- `ai_ops_kit/planning/staleness.py` — проверки протухания: мёртвые ссылки описания и отставание плана от истории (14.08.2026)
- `ai_ops_kit/engine/acceptance_verify.py` — сверка критериев приёмки с результатом: независимый судья + вердикт с ЦИТАТОЙ, проверяемой кодом (B2-14, 2026-08-14)
- `ai_ops_kit/engine/execution_pipeline.py` — единый движок: detect → tool-loop → [worktree] → commit → evidence → гейты → [draft PR] (v2.58–2.62)
- `ai_ops_kit/delivery/pr_open.py` — открытие draft PR через GitHub REST (токен из env; механизм, v2.62)
- `ai_ops_kit/lifecycle/active_work.py` — реестр активных работ + conflict forecast (v2.22)
- `ai_ops_kit/gates/concurrency_preflight.py` — коллизии параллельной работы до старта (v2.28)
- `ai_ops_kit/lifecycle/merge_memory.py` — запись знания задачи в память при мердже (v2.25)
- `ai_ops_kit/engine/worktree.py` — git worktree на WorkItem, изоляция параллельных сессий (v2.24)
- `ai_ops_kit/lifecycle/workitem.py`

## installer/

CLI ai-ops: init/status/diff/update/validate/doctor/migrate для child-репозиториев. Ядро — тонкий
роутер `ai_ops.py`; тяжёлые команды вынесены в сателлиты (загружаются через `_AO_NS=globals()`).

- `installer/ai_ops.py` — точка входа и роутер команд
- `installer/setup_ops.py` — init/setup
- `installer/setup_run.py` — общий бюджет подпроцессов и сохраняемые журналы установки
- `installer/update_ops.py` — update
- `installer/doctor.py` — doctor
- `installer/selftest_ops.py` — selftest
- `installer/aux_commands.py` — вспомогательные команды
- `installer/ci_setup.py` — синхронизация CI
- `installer/child_scaffolding.py` — скаффолдинг дочернего репозитория
- `installer/plan_merge_setup.py` — установка merge-драйвера плана
- `installer/delivered_merge_footprint.py` — контроль объёма доставки при мердже
- `installer/uninstall_ops.py` — preview/apply и локальный журнал удаления
- `installer/uninstall_history.py` — игнор правил Git для оставшейся локальной истории

## migrations/

Механизм миграций между версиями пакета.

- `migrations/README.md`
- `migrations/_template/down.py`
- `migrations/_template/up.py`

## examples/

Примеры: child-конфиг, openspec-demo, feature-blueprint-demo, knowledge-graph-demo, product-health-demo, research-demo (все проходят свои валидаторы в CI).

- `examples/child-config.example.yaml`
- `examples/child-install/.ai/custom/.gitkeep`
- `examples/child-install/.ai/generated/.gitkeep`
- `examples/child-install/.ai/managed/.checksums.json`
- `examples/child-install/.ai/managed/.provenance.json`
- `examples/child-install/.ai/managed/core/rules/ExampleScopeControl.md`
- `examples/child-install/.ai/project/.gitkeep`
- `examples/child-install/.ai/runtime/.gitkeep`
- `examples/child-install/README.md`
- `examples/feature-blueprint-demo/express-checkout/analytics/dashboard-spec.md`
- `examples/feature-blueprint-demo/express-checkout/analytics/tracking-plan.md`
- `examples/feature-blueprint-demo/express-checkout/blueprint.yaml`
- `examples/feature-blueprint-demo/express-checkout/discovery/hypotheses.md`
- `examples/feature-blueprint-demo/express-checkout/discovery/problem-statement.md`
- `examples/feature-blueprint-demo/express-checkout/prd/feature.md`
- `examples/feature-blueprint-demo/express-checkout/ux/ux-flow.md`
- `examples/knowledge-graph-demo/graph.yaml`
- `examples/openspec-demo/openspec/changes/add-csv-export/proposal.md`
- `examples/openspec-demo/openspec/changes/add-csv-export/specs/reports/spec.md`
- `examples/openspec-demo/openspec/changes/add-csv-export/tasks.md`
- `examples/openspec-demo/openspec/specs/reports/spec.md`
- `examples/product-health-demo/input.yaml`
- `examples/research-demo/requests/RR-001.yaml` — демо research-контура: запрос (decision-first)
- `examples/research-demo/evidence/EV-001.yaml`
- `examples/research-demo/evidence/EV-002.yaml`
- `examples/research-demo/decisions/DP-001.yaml` — демо DecisionPackage (confidence=medium, без review)

## .github/

CI пакета (package-quality — 4 параллельные группы), быстрый слой на PR (pr-smoke) и релизный
workflow (release.yml: VERSION в main -> тег + Release; идемпотентен — существующий релиз не пересоздаёт).

- `.github/workflows/performance-baseline.yml` — гейт скорости и памяти (#1409): вручную и ночью по main; время — парой база/кандидат на одной машине, память — против принятой базы.
- `tests/unit/test_performance_baseline_workflow.py` — триггеры, pinned actions и выбор базы гейта скорости и памяти.
- `tests/unit/test_storage_spike.py` — проверки целостности замера #1415 не врут: целый журнал целый, разорванная строка и пропуск seq ловятся, конкурентная дозапись действительно происходит.
- `tests/unit/test_perf_gate.py` — парное время, память против принятой базы, отказы до команд и повторный разбор CI-квитанций 13.11.2026.
- `.github/workflows/package-quality.yml` — обязательный пакетный CI; конечные лимиты исполнения
- `.github/workflows/macos-compatibility.yml` — отдельный наблюдательный macOS smoke, не блокирует PR/выпуск
- `.github/workflows/pr-smoke.yml`
- `.github/workflows/uv-pilot.yml` — пилот воспроизводимого dev-окружения parent (advisory)
- `.github/workflows/release.yml`
- `.github/ci-groups/{fast-1,fast-2,fast-3,fast-4,contracts,selftests-a,selftests-m,selftests-u,selftests-p}.sh` — разбиение полного контура на группы

- `qualification/decision-plane/` — фиксированный smoke-корпус, локальный baseline JSON/Markdown и инструкция живого сравнения current / LLM / Jev; ограничения и незавершённые прогоны объявлены явно
- `ai_ops_kit/providers/skill_context.py` — разрешение объявленных skills до вызова executor; unavailable блокирует стадию (#1251)
- `ai_ops_kit/shared/claim_provenance.py` — происхождение FACT/JUDGMENT/REASONING/HUMAN_DECISION (#1254), используется gate evidence
- `ai_ops_kit/shared/durable_io.py` — общий atomic/fsync/readback writer для lifecycle и verification receipts, без зависимости Quality от Execution.
- `docs/decision-plane-runtime.md` — границы skills binding, обязательной policy и происхождения (#1251/#1252/#1254)
- `ai_ops_kit/devtools/skills_qualification.py` — offline/live квалификация объявленных skills, контекста и обязательного floor (#1251/#1252)
- `qualification/skills-safety/` — фиксированные корпуса, before/after evidence и измерения контекста без Jev

### DecisionProvider (#1248)

- `ai_ops_kit/devtools/decision_provider.py` — внутренний контракт bounded decision, проверка ответа, изоляция state и аудит primary/fallback; фактический потребитель — offline baseline.
- `tests/unit/test_decision_provider.py` — взаимозаменяемость, реальные вызовы, fail-closed и независимый policy floor.
- `qualification/CHANGE-BRIEF-decision-provider-2026-10-06.md` — границы реализации контракта до кода.
- `qualification/decision-provider/` — actual CLI audit proof и границы квалификации контракта.

### Runtime hooks research (#1255)

- `docs/runtime-hooks-research.md` — первичные источники, lifecycle mapping, проект минимального adapter contract и research verdict.
- `qualification/runtime-hooks/` — source metadata и offline schema evidence без model turns.
- `qualification/CHANGE-BRIEF-runtime-hooks-2026-10-06.md` — границы read-only исследования до артефактов.

- `ai_ops_kit/devtools/release_selection.py` — причины включения работ в выпуск по связям со слитыми PR, текущей вехе и приоритету целей.
- `ai_ops_kit/devtools/runtime_context_probe.py` — непоставляемый offline prototype контекста и аудита command hooks.
- `qualification/runtime-context-prototype/` — synthetic native-shape inputs и actual CLI capture, границы доказательств.
- `qualification/CHANGE-BRIEF-runtime-context-2026-10-06.md` — brief перед prototype #1267.

- `qualification/runtime-context-live/` — actual native CLI evidence, controls, source data и ограничения live qualification #1269.
- `qualification/CHANGE-BRIEF-runtime-context-live-2026-10-06.md` — brief перед native экспериментом.

- `docs/codex-product-stage.md` — opt-in одна PRODUCT specification, ограничения native context/audit.
- `qualification/CHANGE-BRIEF-codex-product-stage-2026-10-06.md` — инварианты интеграции native стадии.
- `ai_ops_kit/providers/skill_context.py` — общий serializer и hash-only audit native hook shapes.
- `ai_ops_kit/devtools/codex_stage.py` — bounded Codex stage и kit-owned публикация/гейты.
- `ai_ops_kit/devtools/codex_stage_hook.py` — private SessionStart/deny-all tool hook.
- `ai_ops_kit/devtools/codex_stage_cli.py` — внутренний opt-in вход, не shipped CLI intent.
- `qualification/codex-product-stage/` — настоящий CLI capture одной стадии, вход, артефакт, gate report и source hashes.

- `ai_ops_kit/devtools/commit_hook.py` — адаптер commit-msg: индекс Git, сообщение и координация перед существующим CommitContract (#1410).
- `docs/agent-guides/shell-audit-1410.md` — пофайловый аудит всех shell-входов, границы переноса и проверяемые решения.
- `docs/change-briefs/1410-shell-thin-completion.md` — инварианты и проверка закрытия shell-долга.
- `tests/unit/test_commit_hook.py` — реальные Git/FS регрессии перенесённого commit-msg hook.

- `docs/agent-guides/context-resource.md` — политика и измерения compiled payload (#1403).
- `qualification/context_resource/` — воспроизводимый локальный pipeline с явной разметкой источников.

- `docs/change-briefs/1434-live-session-recovery.md` — восстановление intake и локальные журналы #1434.

- `docs/change-briefs/1434-detached-checkout.md` — привязка сессии к pinned checkout без именованной ветки.
- `docs/change-briefs/1434-session-preparation-resume.md` — подготовка спецификации до execution-claim и продолжение сохранённой постановки.
- `ai_ops_kit/providers/codex_native.py` — проверяемый native text-provider pipeline через Codex app-server; живая квалификация не заявлена.
- `ai_ops_kit/providers/codex_transport.py` — bounded stdio JSON-RPC и завершение собственной process group.
- `ai_ops_kit/providers/codex_native_hook.py` — изолированный workspace текстовой роли и native отказ инструментам.
- `docs/change-briefs/1434-native-codex-provider.md` — границы реализации native Codex provider и локальные доказательства.
- `docs/change-briefs/1434-native-preflight-contract.md` — неактивный проект двухфазного preflight с независимым native запретом tools.
- `docs/change-briefs/fixtures/1434-native-preflight-scenarios.yaml` — синтетические сценарии проекта preflight, не evidence живой квалификации.
- `docs/change-briefs/1434-native-sessionstart-compat.md` — подтверждённая граница SessionStart в Codex 0.147.0 и честный отказ до модели.
- `ai_ops_kit/engops/adoption_evidence.py` — ограниченная проверка байтов managed-инвентаря.
- `ai_ops_kit/engops/adoption.py` — добровольный локальный учёт проектов и наблюдаемой активности;
  `docs/architecture/adoption-opt-in.md` — границы доверия и приватности;
  `docs/agent-guides/adoption-measurement.md` — согласие, экспорт, импорт и сводка.
- `docs/change-briefs/adoption-utc-window.md` — период добровольного учёта по умолчанию, 30 календарных дат UTC.

- `ai_ops_kit/cli/adoption.py` — процессный вход добровольного учёта; библиотека engops возвращает данные без печати.

## Актуализация02.11.2026

- `docs/change-briefs/2026-11-02-repository-reconciliation.md` — границы актуализации без policy/runtime changes.
- `qualification/REPOSITORY-STATUS-2026-11-02.md` — датированный реестр issues/PR, выпуска и оставшихся доказательств.
- `qualification/REPOSITORY-STATUS-2026-11-10.md` — срез 10.11: слитое и закрытое, раздел задач по лентам, отложенные полевые работы.
- `ai_ops_kit/devtools/workitem_trace.py` — read-only проекция существующих journal/usage/run-report одного WorkItem (#1411), без сети и записи.
- `ai_ops_kit/cli/project_session_resume.py` — ограниченный read-only worker prepared CLI resume; `docs/change-briefs/1434-runtime-recovery-delivery.md` и `1434-resume-read-deadline.md` — границы поставки и deadline.
- `docs/change-briefs/1796-resume-deadline-fixture.md` — раздельные реальные пробы холодного запуска и второго чтения resume без изменения рабочих таймаутов.
- `docs/change-briefs/1404-explicit-audit-criterion-ids.md` — явные ID внешних критериев сохраняются при перестановке без повышения доверия к claims.
- `docs/change-briefs/1791-attested-behavior-evidence.md` — внешний анализ связывает удостоверенное review с реальным прогоном, контекстом и сценарным логом, не исполняя проект.
- `docs/agent-guides/external-result-verification.md` — операторское удостоверение источника, привязка существующих review/collection, ограниченный claim и чтение результата внешнего анализа.
- `docs/change-briefs/1434-host-producer-boundary.md` — явный интеграционный блокер при отсутствии native producer модельной квитанции.
- `docs/change-briefs/1434-nonterminal-checkpoint.md` — сохранение полной матрицы прогресса без приёмки; безопасные блокировки общей POSIX-реализации.
- `docs/change-briefs/1626-console-source-paths.md`, `1786-child-console-source-consistency.md` — выбранные владельцем источники дочернего пульта и сохранение семантического текста метрик.
- `docs/change-briefs/1434-hook-read-deadlines.md` — ограниченные read-only фазы проектных hooks до durable-записи.

- `ai_ops_kit/devtools/fleet_rehearsal.py` — предрелизная репетиция установки и отката на закреплённых дочках.
- `tests/unit/test_fleet_release_gate.py` — обязательный предрелизный запуск репетиции.
- `qualification/fleet-rehearsal.yaml` — открытые эталонные репозитории и их неизменяемые Git-снимки.
- `docs/change-briefs/1434-native-finalize.md` — границы native specification evidence и человеческого red-team fallback; незакрытые security/producer blockers.
- `tests/unit/test_native_finalize_specification.py` — действительные native артефакты, сохранённый strict CLI и fail-closed profile.
- `tests/unit/test_native_finalize_security.py` — независимость shell occurrences и сохранение блокировки неподтверждённых SQL/long launches.
- `tests/unit/test_native_red_team_handoff.py` — специализированный human request/ingestion, binding и отрицательные transport fixtures.
- `ai_ops_kit/lifecycle/session_prepared_update.py` — отдельная disposition подготовленной current-session: stock install, исходная base, journal и CAS rollback.
- `tests/unit/test_prepared_session_update.py` — synthetic linked Git/stock install/resume/rollback, неизвестный исход и отмена без выполнения задачи.
- `docs/change-briefs/1434-prepared-update.md` — границы поставки нового Kit в ту же подготовленную задачу.
- `installer/stack_profiles.py` — выбор профиля и подключение навыка или набора.
- `tests/unit/test_stack_presets.py` — установка профиля и поставка навыков через CLI.

- `tests/unit/test_security_commit_inputs.py` — доменная проверка по объектам точного Git-коммита, ошибки источника и сохранность рабочего дерева.

- `ai_ops_kit/lifecycle/session_loss.py`, `session_loss_store.py`, `session_loss_intake.py`, `ai_ops_kit/cli/project_session_loss.py` — bounded orphan loss, immutable disposition, новая canonical квалификация с lineage и explicit hash-bound qualification seal; `docs/agent-guides/session-loss-requalification.md`, `tests/unit/test_session_loss.py`, `tests/unit/test_session_loss_recovery.py`, `tests/unit/test_session_loss_source_alias.py` — протокол, Git/crash/reconcile, bounded source alias и historical-evidence regression.

- `tests/unit/test_session_read_boundary.py` — pure coordination-read boundary, bounded Git root и Windows read-phase/reentrancy без controller import.

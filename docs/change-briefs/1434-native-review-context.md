# Native review: контекст подготовки и цитаты со строками — #1434

Результат: независимый судья получает точное различие подготовки controller и результата current-session; настоящая цитата с относительным source вида file:N-M проверяется в названных строках.
Пути: scoped native review_jobs → проверенный controller preparation context → fresh read-only judge; acceptance-result → engine.acceptance_verify grounding → исходный файл/диапазон; обычный whole-file/diff и evidence=absent сохраняют прежний смысл.
Инварианты: required_evidence/source_per_claim/capability_status и warn/fail остаются blocking. Planned не переписывается в executed и не становится доказательством исполнения. Присутствие источников и смысл вердикта проверяет независимый судья. Невалидный диапазон/цитата вне диапазона не спасается другим файлом/диффом. Для absent диапазон не доказывает отсутствие во всём файле. Реальные literal colon filenames имеют приоритет; новые range-пути canonical/relative/regular, без symlink/drive/outside.
Failure modes: неверный смысл planned-report; подмена его bytes/claim; out-of-bounds/обратные/malformed строки; quote за пределами диапазона; ложное absence по срезу или обход literal-path guard.
Доказательство: red на фактическом source=verification.md:20-23; positive range и plain path без provider read-op; отрицательные ranges/absence/diff fallback/symlink/drive/outside; immutable parent inputs/claim/report/verdict при генерации context; старые warn/fail не меняются; native offline finalize до accepted только с новыми независимыми fixture-verdict, явно не live evidence. Targeted/core/lint, entire-delta review и exact-head CI до merge.
Не входит: нормализация/перезапись чужих verdict, автоматическое снятие warn, самостоятельное выполнение/аттестация моделей, новый scheduler, trust/security/policy, dependencies, VERSION/release, рабочая ИИ-Среда.
Основание: живой Codex0.147.0 source0c48c1c3 дошёл до двух реальных reviewers без дополнительных input receipts. Один warn по отсутствию execution в planned-artifact сохранён; второй pass не заземлился из-за suffix :20-23. Исторический прогон остаётся accepted=false; новая реализация требует независимого перевердикта и нового live-повтора. Приватные traces/пути в Git не публикуются.

## Бюджет модуля

Первый targeted проход:132 PASS; module-size guard отверг рост acceptance_verify.py с682 до744 строк при пороге700. Порог/манифест/состав baseline не меняем. Сокращаем повторные исторические пояснения и docstrings в этом же модуле, сохраняя явные контракты трёх фактов, absence, file/diff grounding и независимости. AST исполняемых неизменяемых функций сверяется с base отдельно. Новый доставляемый модуль не вводится.

## Независимое ревью и повтор проверки

Ревью head32c36421 обнаружило P1: отказ чтения существующего literal source мог перейти к диапазону в другом файле. Добавлены четыре negative cases; range допустим только после доказанного отсутствия буквальных кандидатов, а не после их отказа чтения. Существующий specialized human/model red-team путь не требует generic controller context: он остаётся отдельно и не передаётся same-model reviewer.
Широкий профиль старого head остановлен собственным SIGINT и не считается PASS. Из пяти зафиксированных failures один выявил eager context в specialized fixture; четыре ошибки импорта воспроизвелись на неизменной базе из-за другой editable-копии Кита. Явный PYTHONPATH проверяемого изолированного дерева устранил этот baseline-эффект; глобальные Python-настройки/bootstrap не менялись. Повторный профиль привязывается к новому head и явному исходнику.

## Отказ существующего range-кандидата

Дополнительная независимая проба обнаружила P1 на head bbd7fdcb: PermissionError при чтении существующего b/file.md переходил к другому file.md. Разрешаем git-alias только после начального lstat с FileNotFoundError. Неизвестная metadata, неверный тип и любой последующий отказ (включая исчезновение после успешного lstat) завершают проверку. Пять регрессий включают реальное достижение отказа, отсутствие чтения alias, неизменные bytes и допустимый known-missing путь. Исторический PASS/review и CI старого head не разрешают merge.

Широкий pr-current-python на bbd7fdcb завершился:12724 PASS,13 FAIL,85 SKIP; это не зелёный полный профиль. Сбои относятся к импорту editable-копии из другого checkout и предусловию clean-import при заданном PYTHONPATH; причины перепроверяются отдельно в чистом окружении без изменения bootstrap/гейтов/глобальных настроек.

Итог узкого исправления:156 targeted (range/context/specialized handoff),1070 critical-path,87 contracts/layering/size/public-surface и63 environment rechecks PASS на CPython3.12.16/darwin в отдельном окружении из frozen lock без editable install. Все13 ошибок широкого прогона входят в успешный повтор63; широкий прогон остаётся историческим FAIL, а не переписывается в зелёный. Изменён только fail-closed шов; необходимые полный CI нового head и независимое entire-delta review выполняются отдельно.

## Актуализация базы

Во время CI main продвинулся с86fc43a8 до9317583c (#1701). Штатный premerge отказал до merge. Изменения нового runtime/installer/registry сохранены; разрешён только append-only конфликт индекса Change Brief с обеими строками. Новый интегрированный head требует affected install/runtime tests, core, независимого entire-delta review относительно9317583c и нового exact-head CI; прежние PASS не заменяют этот допуск. Новые Grok/Cursor модели и настройки в этой работе не активируются.

После интеграции9317583c:167 affected range/context/native-red-team/Cursor/team-delivery tests и121 короткий core/contracts PASS, ruff/diff/towncrier PASS. Детерминированные проверки не заявляются живой приёмкой.

Вторая штатная интеграция: main1566262f (#1697) меняет проверку формата merge-коммитов, presenter текста классификации и validator allowlist; production native context/range bytes прежние. Premerge fabd6bb1 отказал до merge, операция подтверждена как невыполненная. Переиспользуется доказательство неизменных167 native/runtime/install cases; новый CI-контракт, release-gate проверки, range и короткий core проверяются отдельно. Никаких исключений для target-base или skipped CI не добавляется.

На интеграции1566262f:167 affected/core/gate tests PASS,2 явно пропущенных случая названы pytest; это целевой профиль, не полный PR suite. Ruff/diff PASS. Новая обязательная CI-проверка не обходится.

Третья смена main:f8654e4f (#1703) добавляет отдельный xAI dev-harness и его квалификационные данные/тесты; native production и весь текущий managed projection не меняются. Собственные native/alias источники прежние. Проверяются детерминированные xAI mocks/trace contract и discovery/critical contracts без XAI credentials, без запуска live harness. Для уменьшения ожидания независимая живая Codex-квалификация изолированного candidate идёт параллельно его CI после independent review; merge допускается только после обоих успешных исходов и штатного premerge. Product runtime/security gates не меняются.

После f8654e4f:112 affected/discovery/core/range checks PASS без XAI credentials; ruff/diff PASS. Ни xAI live harness, ни новая API-модель этой сессией не запускались.

## Найденный обычным запросом intake blocker

Свежая natural-language canary409сек завершилась accepted=false: risk/size без task_type подготовилиQUICK; intake_completeness затем потребовалclassified_type. Prepared run с новым task_type молча вернул старый план. Агент неподдержанно изменил execution.signals через storage primitive, создав расхождение command/signals/RunPlan; это не валидная приёмка и не путь восстановления. Старый trace/state/verdict не исправляются. Stop отказал корректно; расширять continuation/security contract не нужно.

Результат следующего инкремента: текущий агент обязан классифицировать исходный запрос до spec/controller/claim; pending ответ перечисляет допустимые workflows без догадки и без выбора за пользователя. Один набор signals идёт в spec,command,RunPlan и receipt. Подготовленные signals не меняются черезrun; отличающиеся данные явно отклоняются до записи/процесса. Resume/finalize сверяют сохранённые signals с controller argv и семантическими keys подготовленногоRunPlan до checks/review.

Пути: cli.project_session intake/prepare/prepared-resume; cli.project_session_resume bounded read-only check; pipeline_helpers только пример classified field в подсказке; общий team-session protocol. Не меняются workflow/gates/trust/provider/Stop grants. Проверки: missing/invalidtype→pending и0claim/process; исправление через тотже stockrun→RESEARCH и1claim/native evidence job; identical resume неизменен; signals-only/command-only/both tamper→отказ до judge/state writes; прежние timeout/cancel/lock guards остаются. Новых production-модулей/зависимостей не добавляем.

Итог intake до коммита:474 targeted PASS, затем371 affected/core/contracts PASS. Отдельные23 проверки нормализации/подмены PASS. Это целевые наборы с пересечением, не суммарное число уникальных тестов и не полный suite. Нормализация сохраняет canonical workflow IDs, точные registry aliases и порядок первого совпадения; регистр alias не расширяется, чтобы разные объявленные aliases не сливались. Проверка prepared resume сохраняет legacy optional budget и не принимает старый QUICK, созданный из ошибочно неканонического ENGINEERING. Новая живая попытка должна быть на штатно обновлённом отдельном тестовом проекте, старый неуспешный trace не переписывается.

Независимый review7a60 выявил P1: изменение одинаково в signals/argv признака destructive могло сохранить выбранные ключи RunPlan и ослабить применимость. Новый producer фиксирует полный input_signals в hashed controller report; record_prepared и resume сверяют его точно (с task_text), не ограничиваясь производным workflow. Поле аддитивное; отсутствие у legacy report сохраняет прежние проверки и не заявляется новой exact-signals гарантией. У нового producer поле всегда есть; удаление/правка нарушает hash. Пробы покрывают policy flag/произвольный extra key/удаление anchor и отсутствие записи state. CI7a60 также нашёл тестовый файл924>850: новая intake-тема переносится в парный модуль без удаления assertions/повышения потолка. Широкий7a60 остановлен SIGINT после finding, не PASS.

После anchor-fix:233 targeted/core/structural PASS на CPython3.12.16/darwin. Exact сравнение через JSON serialization различает bool/number; legacy означает прочитанный hashed report без поля, а не отсутствие report/hash. 230/1 предыдущего набора объяснялся неверным предположением теста о наличии spec у QUICK; production не ослаблялся. Совместимость старых reports проверена явно. Новые CI и independent review относятся к следующему итоговому head.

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

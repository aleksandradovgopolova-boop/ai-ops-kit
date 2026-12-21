# #1792: дешёвые проверки до дорогих групп CI

Результат: ошибка размера модуля/функции или молчаливого обработчика останавливает существующий lint до выделения раннеров дорогим группам package-quality. Windows в pr-smoke начинает работу после проверки события PR.

Пути: package-quality lint → native needs пяти jobs (quality/clean-install/upgrade-path/pipeline-e2e/smoke-macos); pr-smoke smoke → windows-team-hook. Три существующих unit-файла ратчетов целиком переходят в lint и исключаются из четырёх fast-команд. Общий набор тестов не сокращается; имена jobs, matrix, required-contexts и политика premerge прежние.

Инварианты: lint без if/continue-on-error; зависимые jobs без always и обхода неуспеха. Draft/не-PR/release/manual/history условия сохраняются. Провал/отмена/пропуск не становится PASS; stock premerge и release требуют успешных обязательных результатов. Новых jobs, gates, зависимостей или production-модулей нет.

Сбои: пропущенный needs; всегда исполняемый потомок; условный/неблокирующий lint; утрата или двойное исполнение перенесённых тестов; ошибочное признание skipped jobs успешными. Существующие negative helper tests заголовка/DCO должны действительно проверять pytest.skip.Exception, а не пропускать собственный assert.

Доказательство: реальные clean/broken repo fixtures исполняют точный preflight pytest argv; отрицательный исход ратчета и реальные изменённые байты подтверждаются. Структурные guards DAG/owner проверяются мутациями; существующий premerge отвергает failed/skipped результаты без merge. Один широкий локальный pr-current-python на итоговом коде, независимое ревью и существующий точный CI; по timestamps steps проверяется реальный порядок после lint. Негативный путь планировщика GitHub обоснован native needs и документацией, не выдаётся за живой намеренно испорченный PR.

Границы: DCO/заголовок остаются единственным event-owner в pr-smoke; их ошибка пока не останавливает Linux workflow. Security scan/footprint/docs и другие независимые workflows не сериализуются. Успешный путь может дольше ждать lint: экономия failed-кандидата не объявляется ускорением каждого PR. Разбиение fast-2, малые учётные PR, child-пульты/выпуск/доставка — отдельные критерии #1792.

Источник семантики needs: https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idneeds

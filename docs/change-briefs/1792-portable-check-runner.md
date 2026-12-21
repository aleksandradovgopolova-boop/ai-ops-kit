# #1792: отдельный opt-in runner для переносимых проверок

Результат: владелец может явно направить ровно шесть workflow проверок на согласованный
CI runner через CI_RUNNER_PORTABLE, не меняя CI_RUNNER_LINUX и маршруты выпуска/выкладки.

Пути: templates/ci/{ai-ops-codeql,ai-ops-feature-catalog,ai-ops-feature-coverage,
ai-ops-lint,ai-ops-secret-scan,ai-ops-validate}.yml → доставка stock workflow существующим
installer/ci_setup → native runs-on GitHub. Оба CodeQL jobs (languages/analyze) входят
в выбор: шесть workflow, семь runs-on. Python setup/preflight этих шаблонов учитывают
portable selector: свой runner не получает автоматический setup-python/system pip.

Инварианты: без новой переменной маршруты и условия прежние. PORTABLE имеет приоритет
только в этих шести. Не меняются команды/steps, permissions, contexts, gates, names,
release/deploy и девять остальных потребителей CI_RUNNER_LINUX. Catalog без реестра
по-прежнему не готовит Python. Missing prerequisites остаются fail-closed. Selector
не доказывает исполнение SAST/secret scan и не меняет платформенную семантику проверок.

Failure modes: токен ушёл в release/другой workflow; один CodeQL job остался hosted;
portable-only запускает setup-python/pip; старые ветки условий изменились; advisory
scanner объявлен выполненным без соответствующего evidence.

Доказательство: source-contract exact six consumers/old fallback и таблица необходимых
булевых guard-предикатов; RED portable-only до правки; реальная доставка во временный
child и сохранение остальных bytes; diff against exact base доказывает только runs-on
и необходимые Python guards в шести YAML. Targeted context/pinning/delivery tests,
короткий core smoke и Ruff. Широкий локальный профиль не исполнялся; целевой набор
выбрал root, а явного исключения владельца из требований AGENTS нет. Default route,
локальные toolchain/test dispatch/окружение не менялись; новый remote profile ещё
не квалифицирован. AGENTS требует широкий профиль при изменении окружения: целевые
проверки сами по себе не подтверждают исполнение этого требования, применимость
остаётся ограничением допуска. До применения настройки обязательны независимое
review, точный required CI и отдельный native child proof выбранного runtime/prerequisites;
локальный pytest или зелёный пропущенный scanner job их не заменяют.

Не входит: изменение vars/settings, установка зависимостей/Rosetta/runner, rerun,
новые jobs/modules/deps/gates, child source, billing или ослабление checks_verified.

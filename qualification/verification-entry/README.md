# Наблюдения о границах существующих проверок

[Контракт и решение](../../docs/research/verification-entry/README.md). Дата: 16.12.2026; Python 3.12.16/macOS. [observations.json](observations.json) — результат прямых вызовов существующих функций, не вывод нового CLI. `source_revision` — реальный код среза; `111…`/`222…` внутри RegressionEvidence — явно синтетические параметры, Git не запускался. SHA256 исходных модулей включены в запись. Поле `behavior_verified: false` — ограничение исследователя, а не поле вывода `acceptance_result.check`.

Временный `project/feature.py` содержал:

```python
def filter_region(items, region):
    return items
```

Рядом `test_feature.py` с `def test_existing(): assert True`. Он не запускался и не выдаётся за успешный поведенческий тест. Контрольный файл владельца находился вне `project/`. Перед каждой серией прямых вызовов и после неё сравнивались все пути временного родителя: тип, mode и SHA256 bytes. Для stale-пробы исследователь намеренно дописал комментарий в feature.py; сама повторная проверка его не меняла. Сохранность этих файлов не доказывает отсутствие всех возможных побочных эффектов будущей команды на произвольном Git-проекте.

| Наблюдение | Вход / вызов | Фактический ответ |
|---|---|---|
| no_criteria | `acceptance_verify.verify(root, [], None, revision="1" * 40)` | declared=false, verified=false, met_all=null |
| no_reviewer | То же, criteria=`[{"id":"AC-01","text":"Фильтр возвращает только объекты выбранного региона"}]` | verified=false; undetermined |
| valid_form_with_unfiltered_code | `acceptance_result.check` для met, quote=`return items`, source=`feature.py`, criterion_ids={`AC-01`} | Пустой список ошибок формы; функция не оценивает поведение |
| existing_path_with_unfiltered_code | `phantom_completion.judge_item`: text содержит утверждение и ссылку на файл feature.py в обратных кавычках | proven — файл существует |
| declared_surface_with_unfiltered_code | `feature_coverage.evaluate`: одна implemented-фича со ссылкой `feature.py:1\|filter_region`, такая же synthetic verified-поверхность | pass, coverage_pct_verified=100; входная поверхность сконструирована, экстрактор не запускался |
| code_change_without_test | `regression_evidence.prove(root, "1"*40, "2"*40, {}, changed_files=["feature.py"])` | not_proven, тест не добавлен; ранний возврат без Git/runner |
| fresh_hash | `validate_stale_gates.check_gate(root, gate)`; gate=`{"artifact_hashes":{"feature.py":sha256}}` | Нет stale/warnings только по предоставленному хэшу |
| changed_hash | Тот же gate после намеренного изменения файла | stale с причиной; warnings пуст |

Повторить отдельные прямые вызовы можно в одноразовом каталоге из корня закреплённого Kit, импортируя названные модули. Пример для ключевой границы, без провайдера и запуска проектного кода:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 - <<'PY'
import tempfile
from pathlib import Path
from ai_ops_kit.checks import phantom_completion, acceptance_result
from ai_ops_kit.engine import acceptance_verify
with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    p = root / "feature.py"
    p.write_text("def filter_region(items, region):\n    return items\n", encoding="utf-8")
    before = p.read_bytes()
    print(phantom_completion.judge_item(root, {"text": "Сделано в `feature.py`"}))
    verdict = {"schema_version": 1, "kind": "acceptance-result", "criteria": [
        {"id": "AC-01", "status": "met", "quote": "return items", "source": "feature.py"}]}
    print(acceptance_result.check(verdict, {"AC-01"}))
    result = acceptance_verify.verify(root, [{"id": "AC-01", "text": "Фильтр региона"}], None)
    print(result["verified"], result["criteria"][0]["status"])
    assert p.read_bytes() == before
PY
```

Ожидается structural proven, `[]`, затем `False undetermined`. Это не оценка качества модели. Полный regression proof, CLI, Git-preservation, Windows, произвольный чужой проект и живой независимый reviewer здесь не запускались. Поддерживающие регрессии уже существуют в `tests/unit/test_acceptance_verify*.py`, `test_phantom_completion.py`, `test_feature_coverage.py`, `test_validate_stale_gates.py`, `test_regression_evidence*.py`; новый валидатор или дублирующий тестовый движок не добавляется.

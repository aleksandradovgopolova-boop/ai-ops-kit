# Учебное демо: зелёный тест не доказывает выполнение требования

Пример написан автором специально для обучения. Ошибку не создавала модель; её не обнаруживал текущий CLI Кита. Это не конкурентный benchmark и не доказательство готовности адаптера #1404. [Назад к объяснению](README.md).

Требования к функции `select_region(items, region)`:

| ID | Требование | Вход этой пробы |
|---|---|---|
| AC01 | Оставить только выбранный регион | US и EU, выбран EU |
| AC02 | Сохранить порядок подходящих записей | Две EU-записи в порядке id 3, 1 |
| AC03 | Пустой список остаётся пустым | Пустой список, выбран EU |

## Как повторить

Работать в одноразовом каталоге вне проекта, с Python 3.12; установка Кита, пакетов и модель не нужны. Создать три файла с приведённым содержимым. Это исполняемый учебный пример, а не новый тестовый контур продукта.

`candidate.py` — первоначальная ошибка:

```python
def select_region(items, region):
    return items
```

`test_weak.py` — слабая проверка:

```python
import unittest
from candidate import select_region

class Weak(unittest.TestCase):
    def test_list(self):
        self.assertIsInstance(select_region([], "EU"), list)
```

`test_oracle.py` — проверки названных критериев:

```python
import unittest
from candidate import select_region

class Oracle(unittest.TestCase):
    def test_ac01(self):
        items = [{"id": 1, "region": "US"}, {"id": 2, "region": "EU"}]
        self.assertEqual(select_region(items, "EU"), [items[1]])

    def test_ac02(self):
        items = [{"id": 3, "region": "EU"}, {"id": 1, "region": "EU"}]
        self.assertEqual(select_region(items, "EU"), items)

    def test_ac03(self):
        self.assertEqual(select_region([], "EU"), [])
```

В этом одноразовом каталоге выполнить `python3 -B -m unittest test_weak -v`: одна проверка проходит, хотя фильтра нет. Затем `python3 -B -m unittest test_oracle -v`: AC01 падает, AC02/AC03 проходят. Заменить только тело функции:

```python
def select_region(items, region):
    return [item for item in items if item["region"] == region]
```

Выполнить `python3 -B -m unittest test_weak test_oracle -v`: четыре проверки проходят. Каталог можно сохранить для повторения или удалить после просмотра результатов.

## Фактический результат 16.12.2026

На Python 3.12.16, с исходниками Кита `8da71e09c972df477f2b26848f8f9b09a99e4eb5`, три подпроцесса с таймаутом 15 секунд дали соответственно rc=0, rc=1 и rc=0. Пофайловая опись bytes/modes/types checkout до и после совпала. Модели и сеть не вызывались, рабочий продукт не менялся. Частные stdout/stderr и квитанция сохранены вне репозитория.

Это подтверждает только названные входы и воспроизводимость урока. AC02 здесь проверяет порядок на входе, где все записи подходят; нужны дополнительные смешанные/граничные входы для более сильного вывода. Получение зелёного теста не равно независимой приёмке всей функции. Следующая реализация адаптера должна показать реальный отчёт Кита, включая отказ при отсутствующем/устаревшем основании, прежде чем это станет демонстрацией способности продукта.

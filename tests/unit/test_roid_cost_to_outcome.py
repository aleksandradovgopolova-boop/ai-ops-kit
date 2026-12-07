"""ROID: стоимость прогона привязана к РЕАЛЬНОМУ ИСХОДУ через cost_account (P1, аудит 10 ролей).

НАХОДКА АУДИТА. `providers/cost_account.cost_per_successful_change` считал стоимость одного успешно
ПРОВЕРЕННОГО изменения, но модуль был дормантным (0 не-тестовых импортёров): экономика мерилась в
вакууме, не против того, ДОСТИГ ли прогон цели. Проводка: `engine/ai_ops_run_lifecycle._finalize_run_cost`
переиспользует ту же чистую функцию с фактическими данными прогона и кладёт результат в `rep["roid"]`.

Три грани capability:
  * успешное изменение (ready_for_pr=True) -> cost_per_successful_change = число (стоимость прогона);
  * неуспешное (ready_for_pr=False) -> честное «нет успешного изменения» (cost_per_change=None),
    без деления на ноль (стоимость есть, успешных изменений нет — это потери, а не «дёшево»);
  * cost_account теперь ПРОВЕДЁН в контур — его импортирует рабочий код (не дормант).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from ai_ops_kit.engine.ai_ops_run_lifecycle import _finalize_run_cost


class _FakeOrchestrator:
    """Минимальный оркестратор: отдаёт заранее заданные call-stats, очистка контекста — no-op."""

    def __init__(self, stats):
        self._stats = stats

    def drain_call_stats(self):
        return self._stats

    def clear_call_context(self):
        return None


def _finalize(tmp_path, *, ready_for_pr, cost_usd_est):
    """Прогнать _finalize_run_cost с одним замеренным вызовом и заданным исходом -> rep."""
    rep = {"ready_for_pr": ready_for_pr}
    stats = [{"input_tokens": 1000, "output_tokens": 500, "latency_s": 4.2,
              "cost_usd_est": cost_usd_est}]
    _finalize_run_cost(
        rep, _FakeOrchestrator(stats), model="claude-x",
        jname=tmp_path / "lifecycle-journal.jsonl", fid="wi-1", attempt_id="a1",
        signals={"task_type": "feature"}, plan={"base_workflow": "standard"},
        model_resolution={}, child_root=tmp_path)
    return rep


def test_report_carries_roid_computed_by_cost_account(tmp_path):
    """Отчёт прогона несёт roid, посчитанный cost_account из фактической стоимости+исхода."""
    rep = _finalize(tmp_path, ready_for_pr=True, cost_usd_est=0.30)
    assert "roid" in rep, "отчёт прогона обязан нести секцию roid"
    roid = rep["roid"]
    # Ровно то, что вернула бы чистая cost_account на тех же данных (переиспользование, не копия).
    from ai_ops_kit.providers import cost_account
    expected = cost_account.cost_per_successful_change(
        {"calls_cost": 0.30, "latency_s": 4.2, "delivered_verified": True})
    assert roid["cost_per_successful_change"] == expected["cost_per_change"]
    assert roid["total_cost"] == expected["total_cost"] == pytest.approx(0.30)
    assert roid["delivered_verified"] is True


def test_successful_change_yields_a_number(tmp_path):
    """Успешное проверенное изменение -> cost_per_successful_change = число (стоимость прогона)."""
    rep = _finalize(tmp_path, ready_for_pr=True, cost_usd_est=0.42)
    assert rep["roid"]["cost_per_successful_change"] == pytest.approx(0.42)
    assert rep["roid"]["delivered_verified"] is True


def test_unsuccessful_change_is_honest_not_divide_by_zero(tmp_path):
    """Неуспех -> честное «нет успешного изменения» (None), стоимость видна, деления на ноль нет."""
    rep = _finalize(tmp_path, ready_for_pr=False, cost_usd_est=0.42)
    roid = rep["roid"]
    assert roid["cost_per_successful_change"] is None, \
        "без успешного проверенного изменения cost_per_change обязан быть None, а не 0/деление"
    assert roid["total_cost"] == pytest.approx(0.42), "стоимость есть даже при неуспехе (это потери)"
    assert roid["delivered_verified"] is False
    assert "нет успешного" in roid["note"], "исход неуспеха обязан быть назван честно"


def test_cost_unknown_does_not_crash(tmp_path):
    """Провайдер не вернул стоимость (cost_usd_est=None) -> roid считается без падения."""
    rep = _finalize(tmp_path, ready_for_pr=True, cost_usd_est=None)
    assert rep["roid"]["delivered_verified"] is True
    assert rep["roid"]["total_cost"] is None
    assert rep["roid"]["cost_per_successful_change"] is None


def _load_dormant_module():
    path = Path(__file__).resolve().parents[1] / "contracts" / "test_dormant_inventory.py"
    spec = importlib.util.spec_from_file_location("_dormant_inventory_probe", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cost_account_is_wired_no_longer_dormant():
    """cost_account проведён в контур: рабочий код его импортирует, и он ушёл из KNOWN_DORMANT."""
    tdi = _load_dormant_module()
    name = "ai_ops_kit.providers.cost_account"
    importers = tdi._nontest_importers(tdi._pkg_modules())
    assert importers[name], \
        "cost_account обязан иметь хотя бы один не-тестовый импортёр (проведён в контур прогона)"
    assert name not in tdi.KNOWN_DORMANT, "проведённый в контур модуль обязан уйти из KNOWN_DORMANT"
    assert name not in tdi._dormant_now(), "cost_account больше не должен числиться дормантным"


def test_mixed_known_and_unknown_call_prices_do_not_become_complete_outcome(tmp_path):
    import json

    (tmp_path / ".ai-ops.yaml").write_text(
        "engineering_operating_model:\n  economics:\n"
        "    human_attention_cost_per_intervention_usd: 1.25\n", encoding="utf-8")
    journal = tmp_path / "lifecycle-journal.jsonl"
    stats = [{"input_tokens": 10, "output_tokens": 5, "latency_s": 1,
              "cost_usd_est": cost} for cost in (1.0, None)]
    report = {"ready_for_pr": True, "manual_interventions": 2}
    _finalize_run_cost(
        report, _FakeOrchestrator(stats), model="test-model", jname=journal,
        fid="wi-mixed", attempt_id="a1", signals={"task_type": "feature"},
        plan={"base_workflow": "standard"}, model_resolution={}, child_root=tmp_path)
    records = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    cost_record = next(record for record in records if record["kind"] == "run_cost")
    assert cost_record["calls"] == 2
    assert cost_record["cost_usd_est"] is None
    assert report["cost"]["cost_usd_est"] is None
    assert report["roid_outcome"]["human_attention_cost"] == 2.5
    assert report["roid_outcome"]["complete"] is False
    assert report["roid_outcome"]["cost_per_successful_outcome"] is None


@pytest.mark.parametrize("ready", ["false", "true", 1, None])
def test_lifecycle_rejects_nonboolean_success(tmp_path, ready):
    rep = _finalize(tmp_path, ready_for_pr=ready, cost_usd_est=1)
    assert rep["roid"]["delivered_verified"] is False
    assert rep["roid"]["cost_per_successful_change"] is None
    assert rep["roid"]["total_cost"] == 1
    assert rep["roid_outcome"]["delivered_verified"] is False


@pytest.mark.parametrize("costs", [[float("nan")], [float("inf")], [-1], [True],
                                   ["1"], [1e308, 1e308], [10**400], [1, None]])
def test_lifecycle_invalid_cost_is_unknown_in_report_and_journal(tmp_path, costs):
    import json

    journal = tmp_path / "lifecycle-journal.jsonl"
    rep = {"ready_for_pr": True}
    stats = [{"input_tokens": 1, "output_tokens": 1, "latency_s": 1,
              "cost_usd_est": cost} for cost in costs]
    _finalize_run_cost(
        rep, _FakeOrchestrator(stats), model="test", jname=journal,
        fid="invalid-cost", attempt_id="a1", signals={}, plan={},
        model_resolution={}, child_root=tmp_path)
    assert rep["cost"]["cost_usd_est"] is None
    assert rep["roid"]["total_cost"] is None
    assert rep["roid_outcome"]["cost_per_successful_outcome"] is None
    json.dumps(rep, allow_nan=False)
    records = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    record = next(row for row in records if row["kind"] == "run_cost")
    assert record["cost_usd_est"] is None
    json.dumps(record, allow_nan=False)

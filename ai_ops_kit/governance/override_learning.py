"""Learning from human overrides — прошлые override'ы меняют будущие рекомендации.

Фаза 5 (капстоун), работа `learning-from-human-overrides`. Канал override'ов построен в
`human_override.py` (override_signals); этот модуль ПОТРЕБЛЯЕТ сигнал и меняет рекомендации.

Два применения:
  * `adjust_priority` — если человек переопределил приоритет работы, будущий расчёт приоритета
    для похожей работы учитывает направление override (вверх/вниз).
  * `adjust_risk` — если человек отклонил риск, будущая оценка похожих рисков понижается.

Метод: для каждой рекомендации ищем прошлые override'ы по target-префиксу. Если находим —
сдвигаем score в сторону решения человека. Сила сдвига пропорциональна числу override'ов
(больше override'ов = сильнее сигнал), но ограничена (не может полностью перевернуть оценку).

Не меняет рекомендацию ВСЛЕПУЮ: если override'ов нет — score не изменён (честный unknown).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ai_ops_kit.governance import human_override

# Максимальный сдвиг от одного override (0.0–1.0 шкала)
SINGLE_OVERRIDE_SHIFT = 0.15
# Максимальный суммарный сдвиг (независимо от числа override'ов)
MAX_SHIFT = 0.4


def _count_overrides_for_target(signals: list[dict], target_prefix: str) -> tuple[int, list[str]]:
    """Считает override'ы по префиксу target. Возвращает (count, направления).

    Направление: 'up' если human_decision повышает (priority-up, accept),
    'down' если понижает (priority-down, reject, skip).
    """
    directions: list[str] = []
    for s in signals:
        target = s.get("target", "")
        if not target.startswith(target_prefix):
            continue
        decision = (s.get("human_decision") or "").lower()
        if any(w in decision for w in ("up", "higher", "accept", "approve", "keep")):
            directions.append("up")
        elif any(w in decision for w in ("down", "lower", "reject", "skip", "drop")):
            directions.append("down")
    return len(directions), directions


def _adjust(base: float, count: int, directions: list[str], *, risk: bool = False) -> dict[str, Any]:
    field = "severity" if risk else "score"
    if count == 0:
        return {
            f"adjusted_{field}": base,
            f"base_{field}": base,
            "override_count": 0,
            "override_shift": 0.0,
            "explanation": "без override'ов — оценка не изменена",
        }

    # У риска положительный сдвиг означает снижение severity, у приоритета — повышение score.
    first, second = ("down", "up") if risk else ("up", "down")
    primary, secondary = directions.count(first), directions.count(second)
    net = primary - secondary
    clamped = max(-MAX_SHIFT, min(MAX_SHIFT, net * SINGLE_OVERRIDE_SHIFT))
    adjusted = round(max(0.0, min(1.0, base - clamped if risk else base + clamped)), 3)
    shift = round(clamped, 3)
    if risk:
        explanation = (
            f"риск скорректирован на основе {count} override'ов (reject={primary}, confirm={secondary})"
        )
    else:
        direction_word = "повышен" if net > 0 else "понижен"
        explanation = (
            f"приоритет {direction_word} на основе {count} override'ов "
            f"(up={primary}, down={secondary}, сдвиг={clamped:+.3f})"
        )
    return {
        f"adjusted_{field}": adjusted,
        f"base_{field}": base,
        "override_count": count,
        "override_shift": shift,
        "explanation": explanation,
    }


def adjust_priority(
    root: Path,
    *,
    work_id: str,
    base_score: float,
    registry_rel: str = "decisions/registry.yaml",
) -> dict[str, Any]:
    """Корректирует приоритет работы на основе прошлых override'ов.

    Возвращает:
      adjusted_score: float (0.0–1.0)
      base_score: float (исходный)
      override_count: int
      override_shift: float (фактический сдвиг)
      explanation: str (почему скорректировано или "без override'ов")
    """
    signals = human_override.override_signals(root, registry_rel)
    count, directions = _count_overrides_for_target(signals, f"priority:{work_id}")

    if count == 0:
        # Ищем по более широкому префиксу (priority: без конкретного id)
        count, directions = _count_overrides_for_target(signals, "priority:")

    return _adjust(base_score, count, directions)


def adjust_risk(
    root: Path,
    *,
    risk_category: str,
    base_severity: float,
    registry_rel: str = "decisions/registry.yaml",
) -> dict[str, Any]:
    """Корректирует оценку риска на основе прошлых override'ов.

    Если человек отклонял риск этой категории — severity понижается.
    """
    signals = human_override.override_signals(root, registry_rel)
    count, directions = _count_overrides_for_target(signals, f"risk:{risk_category}")

    return _adjust(base_severity, count, directions, risk=True)

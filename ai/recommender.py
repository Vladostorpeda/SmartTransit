"""Модуль рекомендаций диспетчеру (экспертная система на правилах).

Вход: прогноз пассажиропотока на ближайшие часы, текущий интервал движения,
число автобусов на линии, фактические интервалы между соседними автобусами.
Выход: список рекомендаций с приоритетом и объяснением. Итоговое решение
принимает диспетчер (принять / отклонить) — подраздел 1.7 отчёта.

Правила:
  R1  load > 1.00           → выпустить резервный автобус (высокий приоритет)
  R2  0.85 < load ≤ 1.00    → сократить интервал (средний приоритет)
  R3  load < 0.30 и автобусов > 2 → увеличить интервал / вернуть автобус в резерв
  R4  фактический интервал < 35 % планового → «пакетирование», задержать автобус
"""
from __future__ import annotations

from dataclasses import dataclass, field

from data.network import BUS_CAPACITY

HIGH_LOAD = 0.85
OVERLOAD = 1.0
LOW_LOAD = 0.30
BUNCHING_RATIO = 0.35


@dataclass
class Recommendation:
    route_id: int
    action: str            # add_bus | reduce_interval | increase_interval | hold_bus
    priority: str          # high | medium | low
    load: float
    title: str
    explanation: str
    params: dict = field(default_factory=dict)


def line_capacity(buses_on_line: int, cycle_min: float) -> float:
    """Провозная способность маршрута, пасс./час."""
    if buses_on_line <= 0 or cycle_min <= 0:
        return 0.0
    interval = cycle_min / buses_on_line
    return 60 / interval * BUS_CAPACITY


def recommend_for_route(route_id: int, route_number: str, forecast: list[tuple[int, int]],
                        buses_on_line: int, cycle_min: float,
                        headways_min: list[float] | None = None) -> list[Recommendation]:
    """forecast: [(час, пассажиров), …] на ближайшие часы."""
    recs: list[Recommendation] = []
    if not forecast:
        return recs
    interval = cycle_min / max(buses_on_line, 1)
    cap = line_capacity(buses_on_line, cycle_min)
    peak_hour, peak_pax = max(forecast, key=lambda x: x[1])
    load = peak_pax / cap if cap else 9.99

    if load > OVERLOAD:
        need = int(peak_pax / (60 * BUS_CAPACITY / cycle_min)) + 1 - buses_on_line
        need = max(1, need)
        new_interval = cycle_min / (buses_on_line + need)
        recs.append(Recommendation(
            route_id, "add_bus", "high", round(load, 2),
            f"Маршрут №{route_number}: выпустить {need} доп. автобус(а)",
            f"К {peak_hour}:00 ожидается {peak_pax} пасс./час при провозной способности "
            f"{int(cap)} (загрузка {load:.0%}). Интервал сократится с {interval:.1f} до {new_interval:.1f} мин.",
            {"add_buses": need, "new_interval_min": round(new_interval, 1)}))
    elif load > HIGH_LOAD:
        new_interval = max(3.0, interval * HIGH_LOAD / load * 0.95)
        recs.append(Recommendation(
            route_id, "reduce_interval", "medium", round(load, 2),
            f"Маршрут №{route_number}: сократить интервал до {new_interval:.1f} мин",
            f"Прогноз на {peak_hour}:00 — {peak_pax} пасс./час, загрузка {load:.0%} "
            f"(порог {HIGH_LOAD:.0%}). Текущий интервал {interval:.1f} мин.",
            {"new_interval_min": round(new_interval, 1)}))
    elif load < LOW_LOAD and buses_on_line > 2:
        recs.append(Recommendation(
            route_id, "increase_interval", "low", round(load, 2),
            f"Маршрут №{route_number}: вернуть 1 автобус в резерв",
            f"Загрузка на ближайшие часы не превышает {load:.0%}. Можно увеличить интервал "
            f"с {interval:.1f} до {cycle_min / (buses_on_line - 1):.1f} мин без потери качества.",
            {"remove_buses": 1}))

    if headways_min:
        tight = [h for h in headways_min if h < interval * BUNCHING_RATIO]
        if tight:
            gap = min(tight)
            # интервал меньше минуты выводим словами: «0.0 мин» выглядит как ошибка расчёта (B-08)
            fact = ("Соседние автобусы идут практически вплотную (интервал менее 1 мин)" if gap < 1
                    else f"Фактический интервал между соседними автобусами {gap:.1f} мин")
            recs.append(Recommendation(
                route_id, "hold_bus", "medium", round(load, 2),
                f"Маршрут №{route_number}: пакетирование автобусов",
                f"{fact} при плановом {interval:.0f} мин. Рекомендуется задержать следующий автобус "
                f"на остановке на {interval / 2 - gap / 2:.0f} мин.",
                {"hold_min": round(interval / 2 - gap / 2, 1)}))
    return recs

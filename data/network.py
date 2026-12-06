"""Описание маршрутной сети SmartTransit (упрощённая модель сети г. Алматы).

Остановки и маршруты заданы вручную по реальным улицам города, координаты
приблизительные. Сеть используется и генератором данных, и серверной частью.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

# id, название, широта, долгота
STOPS = [
    (1, "Алматы-1 (вокзал)", 43.3418, 76.9497),
    (2, "Рынок Барахолка", 43.2905, 76.8920),
    (3, "Зелёный базар", 43.2647, 76.9520),
    (4, "ЦУМ", 43.2600, 76.9445),
    (5, "Абая – Достык", 43.2410, 76.9567),
    (6, "Площадь Республики", 43.2384, 76.9455),
    (7, "Абая – Байтурсынова", 43.2405, 76.9290),
    (8, "КазНУ (Аль-Фараби)", 43.2238, 76.9240),
    (9, "Mega Center", 43.2018, 76.8920),
    (10, "Сайран", 43.2425, 76.8640),
    (11, "Алтын Орда", 43.2440, 76.8380),
    (12, "Саяхат", 43.2690, 76.9575),
    (13, "Райымбека – Сейфуллина", 43.2665, 76.9355),
    (14, "Райымбека – Тлендиева", 43.2685, 76.8760),
    (15, "Аэропорт", 43.3460, 77.0115),
    (16, "Жетысу", 43.2310, 76.8720),
    (17, "Достык Плаза", 43.2330, 76.9560),
    (18, "Медеу (нижняя)", 43.2150, 76.9800),
    (19, "Университет Туран", 43.2245, 76.9370),
    (20, "Тимирязева – Манаса", 43.2300, 76.9110),
    (21, "Аксай", 43.2275, 76.8450),
    (22, "Орбита", 43.2050, 76.8650),
    (23, "Сатпаева – Розыбакиева", 43.2350, 76.8980),
    (24, "Толе би – Ауэзова", 43.2520, 76.9180),
    (25, "Казахфильм", 43.2190, 76.9000),
    (26, "Алмагуль", 43.2160, 76.9190),
    (27, "Дворец Республики", 43.2365, 76.9585),
    (28, "Шаңырак", 43.2860, 76.8700),
]

# id, номер, название, список остановок, базовый спрос (пасс./час в пик), длина цикла (мин)
ROUTES = [
    (1, "2", "Вокзал – Mega Center", [1, 2, 24, 7, 20, 25, 9], 620),
    (2, "12", "Саяхат – Алтын Орда", [12, 13, 4, 24, 10, 11], 540),
    (3, "32", "Аэропорт – Площадь Республики", [15, 12, 3, 4, 6], 480),
    (4, "45", "Достык – Аксай", [27, 17, 5, 6, 7, 23, 16, 21], 700),
    (5, "63", "КазНУ – Зелёный базар", [8, 19, 7, 4, 3], 560),
    (6, "78", "Медеу – Орбита", [18, 17, 5, 19, 26, 25, 22], 760),
    (7, "92", "Шаңырак – ЦУМ", [28, 14, 2, 24, 4], 450),
    (8, "121", "Туран – Сайран", [19, 8, 20, 23, 10], 410),
]

BUS_CAPACITY = 85  # средняя вместимость автобуса, пассажиров
PEAK_HOURS = (7, 8, 9, 17, 18, 19)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Расстояние между двумя точками на сфере, км."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


STOP_BY_ID = {s[0]: s for s in STOPS}

# Линии перегонов по улицам (ключ «a-b», a < b; точки [широта, долгота] от a к b).
# Построены один раз сервисом OSRM по данным OpenStreetMap и используются только
# для отображения: длины перегонов, время рейса и все расчёты остаются прежними.
ROAD_SHAPES_FILE = Path(__file__).with_name("road_shapes.json")
SHAPE_SNAP_KM = 0.3  # если остановку перенесли дальше этого расстояния, линия устарела


def _load_road_shapes() -> dict[str, list[list[float]]]:
    try:
        return json.loads(ROAD_SHAPES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


ROAD_SHAPES = _load_road_shapes()


def segment_path(a_id: int, a_lat: float, a_lon: float,
                 b_id: int, b_lat: float, b_lon: float) -> list[tuple[float, float]]:
    """Точки перегона от остановки a к остановке b по улицам.

    Если линии для пары остановок нет (например, маршрут создан администратором)
    или остановку переместили, перегон показывается прямой.
    """
    a, b = (a_lat, a_lon), (b_lat, b_lon)
    pts = ROAD_SHAPES.get(f"{min(a_id, b_id)}-{max(a_id, b_id)}")
    if not pts:
        return [a, b]
    if a_id > b_id:
        pts = pts[::-1]
    if (haversine_km(*a, *pts[0]) > SHAPE_SNAP_KM or haversine_km(*b, *pts[-1]) > SHAPE_SNAP_KM):
        return [a, b]
    return [a, *(tuple(p) for p in pts), b]


def route_path(stops: list[tuple[int, float, float]]) -> list[tuple[float, float]]:
    """Линия всего маршрута по улицам; stops: [(id, широта, долгота), …] по порядку."""
    out: list[tuple[float, float]] = []
    for (ia, la, oa), (ib, lb, ob) in zip(stops, stops[1:]):
        seg = segment_path(ia, la, oa, ib, lb, ob)
        out.extend(seg if not out else seg[1:])
    return out or [(s[1], s[2]) for s in stops]


def point_along(path: list[tuple[float, float]], frac: float) -> tuple[float, float]:
    """Точка на ломаной, делящая её длину в отношении frac (0..1)."""
    if len(path) == 1:
        return path[0]
    lens = [haversine_km(*p, *q) for p, q in zip(path, path[1:])]
    target = max(0.0, min(1.0, frac)) * sum(lens)
    for (p, q), d in zip(zip(path, path[1:]), lens):
        if target <= d and d > 0:
            k = target / d
            return (p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k)
        target -= d
    return path[-1]


def route_segments_km(stop_ids: list[int]) -> list[float]:
    """Длины перегонов маршрута (км) с поправкой на извилистость улиц (×1.3)."""
    out = []
    for a, b in zip(stop_ids, stop_ids[1:]):
        sa, sb = STOP_BY_ID[a], STOP_BY_ID[b]
        out.append(haversine_km(sa[2], sa[3], sb[2], sb[3]) * 1.3)
    return out


def congestion_factor(hour: int, weekday: int) -> float:
    """Коэффициент загруженности дорог: 1.0 — свободно, >1 — медленнее."""
    base = 1.0
    if weekday < 5:
        if hour in (7, 8, 9):
            base = 1.75 if hour == 8 else 1.5
        elif hour in (17, 18, 19):
            base = 1.85 if hour == 18 else 1.55
        elif 10 <= hour <= 16:
            base = 1.25
    else:
        if 11 <= hour <= 19:
            base = 1.2
    if hour >= 22 or hour <= 5:
        base = 0.85
    return base


def weather_factor(precip: int, temp: float) -> float:
    """Влияние погоды: 0 — нет осадков, 1 — дождь, 2 — снег."""
    f = {0: 1.0, 1: 1.12, 2: 1.3}[precip]
    if temp < -15:
        f *= 1.08
    return f


def demand_profile(hour: int, weekday: int) -> float:
    """Доля пикового спроса в данный час (0..1)."""
    if hour < 6 or hour > 23:
        return 0.05
    if weekday < 5:
        table = {6: 0.35, 7: 0.85, 8: 1.0, 9: 0.75, 10: 0.5, 11: 0.45, 12: 0.5,
                 13: 0.52, 14: 0.48, 15: 0.5, 16: 0.62, 17: 0.9, 18: 1.0,
                 19: 0.78, 20: 0.5, 21: 0.35, 22: 0.22, 23: 0.12}
    else:
        table = {6: 0.15, 7: 0.25, 8: 0.35, 9: 0.45, 10: 0.55, 11: 0.65, 12: 0.7,
                 13: 0.72, 14: 0.7, 15: 0.68, 16: 0.66, 17: 0.62, 18: 0.58,
                 19: 0.5, 20: 0.4, 21: 0.3, 22: 0.2, 23: 0.1}
    return table[hour]

"""Имитация телеметрии GPS в реальном времени.

Подключения к реальным трекерам автопарка нет, поэтому положение автобусов
рассчитывается детерминированно от текущего времени: каждый автобус движется
по маршруту «туда-обратно», а небольшое смещение фазы создаёт реалистичные
отклонения интервалов (в том числе «пакетирование»). Задержка автобуса зависит
от загруженности дорог в текущий час. Положение пересчитывается при каждом
запросе (требование: обновление не реже 1 раза в 30 с).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from data.network import congestion_factor, haversine_km, point_along, segment_path

ALMATY_TZ = timezone(timedelta(hours=5))
FREE_SPEED_KMH = 24.0
DWELL_MIN = 0.6
LAYOVER_MIN = 5.0


def now_local() -> datetime:
    return datetime.now(ALMATY_TZ).replace(tzinfo=None)


@dataclass
class RouteGeo:
    route_id: int
    number: str
    stops: list[tuple[int, str, float, float]]  # (stop_id, name, lat, lon)
    seg_km: list[float]
    cycle_min: float
    one_way_min: float
    # линии перегонов по улицам (только для координат на карте, в расчётах не участвуют)
    paths: list[list[tuple[float, float]]] = field(default_factory=list)

    @classmethod
    def build(cls, route_id: int, number: str, stops: list[tuple[int, str, float, float]]) -> "RouteGeo":
        seg = [haversine_km(a[2], a[3], b[2], b[3]) * 1.3 for a, b in zip(stops, stops[1:])]
        one_way = sum(seg) / FREE_SPEED_KMH * 60 * 1.25 + DWELL_MIN * len(seg)
        paths = [segment_path(a[0], a[2], a[3], b[0], b[2], b[3]) for a, b in zip(stops, stops[1:])]
        return cls(route_id, number, stops, seg, 2 * one_way + 2 * LAYOVER_MIN, one_way, paths)


@dataclass
class BusState:
    bus_id: int
    plate: str
    route_id: int
    lat: float
    lon: float
    direction: int        # +1 вперёд по списку остановок, -1 обратно
    next_seq: int         # индекс следующей остановки
    progress: float       # 0..1 доля пройденного перегона
    delay_min: float
    load_ratio: float


def bus_delay(bus_id: int, t: datetime) -> float:
    cong = congestion_factor(t.hour, t.weekday())
    minutes = t.hour * 60 + t.minute + t.second / 60
    wave = 3.0 * math.sin(minutes / 17.0 + bus_id * 1.7)
    return round(max(-1.0, (cong - 1.0) * 7 + wave), 1)


def simulate_route(geo: RouteGeo, buses: list[tuple[int, str]], t: datetime,
                   load_ratio: float) -> list[BusState]:
    """buses: [(bus_id, plate), …] — автобусы на линии этого маршрута."""
    out: list[BusState] = []
    k = len(buses)
    if k == 0 or len(geo.stops) < 2:
        return out
    minutes = t.hour * 60 + t.minute + t.second / 60 + t.toordinal() * 1440
    for idx, (bus_id, plate) in enumerate(buses):
        amp = 0.05 if bus_id % 9 == 0 else 0.012  # отдельные автобусы сбиваются с графика
        jitter = amp * math.sin(minutes / 23.0 + bus_id)
        phase = (minutes / geo.cycle_min + idx / k + jitter) % 1.0
        pos_min = phase * geo.cycle_min
        if pos_min < LAYOVER_MIN:
            direction, along = 1, 0.0
        elif pos_min < LAYOVER_MIN + geo.one_way_min:
            direction, along = 1, (pos_min - LAYOVER_MIN) / geo.one_way_min
        elif pos_min < 2 * LAYOVER_MIN + geo.one_way_min:
            direction, along = -1, 0.0
        else:
            direction, along = -1, (pos_min - 2 * LAYOVER_MIN - geo.one_way_min) / geo.one_way_min
        total = sum(geo.seg_km)
        target = along * total
        stops = geo.stops if direction == 1 else list(reversed(geo.stops))
        segs = geo.seg_km if direction == 1 else list(reversed(geo.seg_km))
        acc, i = 0.0, 0
        while i < len(segs) - 1 and acc + segs[i] < target:
            acc += segs[i]
            i += 1
        frac = 0.0 if segs[i] == 0 else min(1.0, max(0.0, (target - acc) / segs[i]))
        a, b = stops[i], stops[i + 1]
        if geo.paths:
            # та же доля перегона, но вдоль линии по улицам, а не по прямой
            fwd = i if direction == 1 else len(segs) - 1 - i
            path = geo.paths[fwd] if direction == 1 else geo.paths[fwd][::-1]
            lat, lon = point_along(path, frac)
        else:
            lat = a[2] + (b[2] - a[2]) * frac
            lon = a[3] + (b[3] - a[3]) * frac
        next_seq = (i + 1) if direction == 1 else (len(geo.stops) - 2 - i)
        noise = 0.15 * math.sin(minutes / 11.0 + bus_id * 2.3)
        out.append(BusState(bus_id, plate, geo.route_id, round(lat, 6), round(lon, 6), direction,
                            next_seq, round(frac, 3), bus_delay(bus_id, t),
                            round(max(0.05, load_ratio + noise), 2)))
    return out


def headways(geo: RouteGeo, states: list[BusState]) -> list[float]:
    """Фактические интервалы между соседними автобусами одного направления, мин."""
    total = sum(geo.seg_km)
    res = []
    for d in (1, -1):
        pos = []
        for s in states:
            if s.direction != d:
                continue
            seq_forward = s.next_seq if d == 1 else (len(geo.stops) - 1 - s.next_seq)
            passed = sum((geo.seg_km if d == 1 else list(reversed(geo.seg_km)))[:seq_forward - 1])
            seg = (geo.seg_km if d == 1 else list(reversed(geo.seg_km)))[seq_forward - 1]
            pos.append(passed + seg * s.progress)
        pos.sort()
        for x, y in zip(pos, pos[1:]):
            if total:
                res.append(round((y - x) / total * geo.one_way_min, 1))
    return res

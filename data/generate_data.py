"""Генератор исторического датасета SmartTransit.

Реальная телеметрия автопарка Алматы в открытом доступе отсутствует, поэтому
набор данных синтезируется по модели, учитывающей факторы из подраздела 1.2
отчёта: топологию сети (длины перегонов), час пик, день недели, погоду,
праздники и накопленную задержку автобуса.

Результат:
  data/raw/weather.csv          — погода по дням
  data/raw/eta_observations.csv — наблюдения времени в пути между остановками
  data/raw/passenger_flow.csv   — почасовой пассажиропоток по маршрутам

Запуск:  python -m data.generate_data
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from data.network import (
    PEAK_HOURS,
    ROUTES,
    congestion_factor,
    demand_profile,
    route_segments_km,
    weather_factor,
)

RAW_DIR = Path(__file__).resolve().parent / "raw"
FREE_SPEED_KMH = 24.0     # скорость в свободных условиях
DWELL_MIN = 0.6           # средняя стоянка на остановке, мин
HOLIDAYS = {date(2026, 10, 25)}  # День Республики


def make_weather(days: list[date], rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for d in days:
        # температура понижается от сентября к концу ноября
        t_mean = 22 - (d - days[0]).days * 0.3
        temp = float(np.round(t_mean + rng.normal(0, 3.5), 1))
        p = rng.random()
        if temp <= 0:
            precip = 2 if p < 0.30 else (1 if p < 0.38 else 0)
        else:
            precip = 1 if p < 0.22 else 0
        rows.append({"date": d.isoformat(), "temp": temp, "precip": precip})
    return pd.DataFrame(rows)


def make_eta(days, weather, rng, trips_per_hour=3) -> pd.DataFrame:
    w = weather.set_index("date")
    rows = []
    for route_id, _num, _name, stops, _demand in ROUTES:
        seg = route_segments_km(stops)
        route_noise = 1 + (route_id % 3) * 0.04  # «характер» маршрута
        for d in days:
            ds = d.isoformat()
            temp, precip = float(w.loc[ds, "temp"]), int(w.loc[ds, "precip"])
            wd = d.weekday()
            for hour in range(6, 24):
                cong = congestion_factor(hour, wd)
                wf = weather_factor(precip, temp)
                load = demand_profile(hour, wd)
                for _ in range(trips_per_hour):
                    i = int(rng.integers(0, len(stops) - 1))
                    j = int(rng.integers(i + 1, len(stops)))
                    n = j - i
                    dist = float(sum(seg[i:j]))
                    scheduled = dist / FREE_SPEED_KMH * 60 * 1.25 + DWELL_MIN * n
                    # уже накопленная задержка автобуса (мин)
                    cur_delay = float(np.round(rng.exponential(1.2 * cong * wf) - 0.5, 1))
                    cur_delay = max(cur_delay, -2.0)
                    # «истинное» время в пути
                    eps = rng.lognormal(0, 0.08)
                    incident = rng.random() < 0.02
                    travel = (dist / FREE_SPEED_KMH * 60) * cong * wf * route_noise * eps
                    travel += DWELL_MIN * n * (1 + 0.8 * load)
                    travel += 0.25 * max(cur_delay, 0)  # задержка распространяется
                    if incident:
                        travel += rng.uniform(4, 12)
                    rows.append({
                        "date": ds, "route_id": route_id, "hour": hour,
                        "weekday": wd, "is_peak": int(hour in PEAK_HOURS),
                        "from_seq": i, "n_stops": n, "distance_km": round(dist, 3),
                        "scheduled_min": round(scheduled, 2),
                        "current_delay_min": cur_delay,
                        "temp": temp, "precip": precip,
                        "travel_min": round(float(travel), 2),
                    })
    return pd.DataFrame(rows)


def make_flow(days, weather, rng) -> pd.DataFrame:
    w = weather.set_index("date")
    rows = []
    for route_id, _num, _name, _stops, demand in ROUTES:
        for d in days:
            ds = d.isoformat()
            temp, precip = float(w.loc[ds, "temp"]), int(w.loc[ds, "precip"])
            wd = d.weekday()
            holiday = int(d in HOLIDAYS)
            for hour in range(6, 24):
                prof = demand_profile(hour, 6 if holiday else wd)
                mult = {0: 1.0, 1: 1.08, 2: 1.14}[precip]
                if temp < -10:
                    mult *= 1.05
                # начало учебного года: в сентябре чуть больше студентов
                if d.month == 9 and route_id in (5, 8):
                    mult *= 1.1
                lam = demand * prof * mult
                pax = max(0.0, rng.normal(lam, lam * 0.08 + 5))
                rows.append({
                    "date": ds, "route_id": route_id, "hour": hour,
                    "weekday": wd, "is_weekend": int(wd >= 5), "is_holiday": holiday,
                    "is_peak": int(hour in PEAK_HOURS), "month": d.month,
                    "temp": temp, "precip": precip, "passengers": int(round(pax)),
                })
    df = pd.DataFrame(rows).sort_values(["route_id", "date", "hour"]).reset_index(drop=True)
    # лаговые признаки: тот же час неделю назад и предыдущий час
    df["lag_week"] = df.groupby(["route_id", "hour"])["passengers"].shift(7)
    df["lag_hour"] = df.groupby(["route_id", "date"])["passengers"].shift(1)
    df = df.dropna(subset=["lag_week"]).copy()
    df["lag_hour"] = df["lag_hour"].fillna(df["lag_week"])
    df[["lag_week", "lag_hour"]] = df[["lag_week", "lag_hour"]].astype(int)
    return df.reset_index(drop=True)


def main(seed: int = 42, start: str = "2026-09-01", n_days: int = 88) -> None:
    rng = np.random.default_rng(seed)
    d0 = date.fromisoformat(start)
    days = [d0 + timedelta(days=k) for k in range(n_days)]
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    weather = make_weather(days, rng)
    eta = make_eta(days, weather, rng)
    flow = make_flow(days, weather, rng)

    weather.to_csv(RAW_DIR / "weather.csv", index=False)
    eta.to_csv(RAW_DIR / "eta_observations.csv", index=False)
    flow.to_csv(RAW_DIR / "passenger_flow.csv", index=False)
    print(f"weather: {len(weather)} строк, eta: {len(eta)} строк, flow: {len(flow)} строк")
    print(f"Файлы сохранены в {RAW_DIR}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Генерация датасета SmartTransit")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--days", type=int, default=88)
    args = ap.parse_args()
    main(seed=args.seed, n_days=args.days)

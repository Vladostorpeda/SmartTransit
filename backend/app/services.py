"""Бизнес-логика: состояние сети, ETA, прогноз пассажиропотока, рекомендации."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ai.predictor import Predictor
from ai.recommender import line_capacity, recommend_for_route
from backend.app.models import Bus, Notification, Recommendation, Route
from backend.app.simulation import BusState, RouteGeo, headways, now_local, simulate_route
from data.network import demand_profile

log = logging.getLogger("smarttransit")
ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
ON_TIME_MIN = 2.0      # задержка до 2 мин считается «по расписанию»
DELAY_NOTIFY_MIN = 5.0


class TransitService:
    def __init__(self, predictor: Predictor | None = None):
        self.predictor = predictor or Predictor()
        self._load_history()
        self._load_weather()

    # --- исторические данные ------------------------------------------------
    def _load_history(self) -> None:
        self.history: dict[tuple[int, int, int], int] = {}
        path = RAW / "passenger_flow.csv"
        if not path.exists():
            return
        df = pd.read_csv(path).sort_values("date")
        last = df.groupby(["route_id", "weekday", "hour"]).tail(1)
        for r in last.itertuples():
            self.history[(int(r.route_id), int(r.weekday), int(r.hour))] = int(r.passengers)

    def _load_weather(self) -> None:
        self.weather = {"temp": 0.0, "precip": 0}
        path = RAW / "weather.csv"
        if path.exists():
            w = pd.read_csv(path)
            today = now_local().date().isoformat()
            row = w[w["date"] == today]
            row = row.iloc[-1] if len(row) else w.iloc[-1]
            self.weather = {"temp": float(row["temp"]), "precip": int(row["precip"])}

    def set_weather(self, temp: float, precip: int) -> dict:
        self.weather = {"temp": float(temp), "precip": int(precip)}
        return self.weather

    def history_value(self, route: Route, weekday: int, hour: int) -> int:
        v = self.history.get((route.id, weekday, hour))
        if v is None:  # «холодный старт»: нового маршрута нет в истории
            v = int(route.base_demand * demand_profile(hour, weekday))
        return v

    # --- сеть ------------------------------------------------------------------
    @staticmethod
    def load_routes(db: Session) -> list[Route]:
        return list(db.scalars(select(Route).options(
            selectinload(Route.stops), selectinload(Route.buses)).order_by(Route.id)))

    @staticmethod
    def geo(route: Route) -> RouteGeo:
        stops = [(rs.stop.id, rs.stop.name, rs.stop.lat, rs.stop.lon) for rs in route.stops]
        return RouteGeo.build(route.id, route.number, stops)

    def current_load(self, route: Route, geo: RouteGeo, t: datetime, n_on_line: int) -> float:
        cap = line_capacity(n_on_line, geo.cycle_min)
        pax = self.history_value(route, t.weekday(), min(max(t.hour, 6), 23))
        return round(pax / cap, 2) if cap else 0.0

    def network_state(self, db: Session, t: datetime | None = None):
        t = t or now_local()
        result = []
        for r in self.load_routes(db):
            geo = self.geo(r)
            on_line = sorted([b for b in r.buses if b.status == "on_line"], key=lambda b: b.id)
            load = self.current_load(r, geo, t, len(on_line))
            states = simulate_route(geo, [(b.id, b.plate) for b in on_line], t, load)
            result.append((r, geo, states))
        return result

    def summary(self, db: Session) -> dict:
        t = now_local()
        state = self.network_state(db, t)
        buses = [s for _, _, st in state for s in st]
        delayed = [s for s in buses if s.delay_min > ON_TIME_MIN]
        routes = []
        for r, geo, st in state:
            avg_delay = round(sum(max(0.0, s.delay_min) for s in st) / len(st), 1) if st else 0.0  # опережение не считается задержкой
            load = self.current_load(r, geo, t, len(st))
            routes.append({"route_id": r.id, "number": r.number, "name": r.name, "color": r.color,
                           "buses": len(st), "avg_delay_min": avg_delay, "load": load,
                           "interval_min": round(geo.cycle_min / len(st), 1) if st else None})
        return {"time": t.isoformat(timespec="seconds"), "weather": self.weather,
                "buses_on_line": len(buses), "on_time": len(buses) - len(delayed),
                "delayed": len(delayed), "routes": routes}

    # --- ETA ---------------------------------------------------------------------
    def arrivals(self, db: Session, stop_id: int, limit: int = 8) -> list[dict]:
        t = now_local()
        candidates: list[tuple[Route, RouteGeo, BusState, int, float]] = []
        for r, geo, states in self.network_state(db, t):
            ids = [s[0] for s in geo.stops]
            if stop_id not in ids:
                continue
            target = ids.index(stop_id)
            for s in states:
                if s.direction == 1 and s.next_seq <= target:
                    n = target - s.next_seq + 1
                    dist = geo.seg_km[s.next_seq - 1] * (1 - s.progress) + sum(geo.seg_km[s.next_seq:target])
                    candidates.append((r, geo, s, n, dist))
                elif s.direction == -1 and s.next_seq >= target:
                    n = s.next_seq - target + 1
                    dist = geo.seg_km[s.next_seq] * (1 - s.progress) + sum(geo.seg_km[target:s.next_seq])
                    candidates.append((r, geo, s, n, dist))
        rows = [{"route_id": r.id, "hour": t.hour, "weekday": t.weekday(),
                 "from_seq": max(0, s.next_seq - 1), "n_stops": n, "distance_km": dist,
                 "current_delay_min": s.delay_min, **self.weather} for r, _, s, n, dist in candidates]
        etas = self.predictor.predict_eta(rows)
        out = []
        for (r, geo, s, n, dist), eta in zip(candidates, etas):
            sched = self.predictor.scheduled_minutes(dist, n)
            towards = geo.stops[-1][1] if s.direction == 1 else geo.stops[0][1]
            out.append({"route_id": r.id, "number": r.number, "color": r.color, "plate": s.plate,
                        "towards": towards, "eta_min": eta, "scheduled_min": round(sched, 1),
                        "delay_min": round(max(0.0, eta - sched), 1), "stops_away": n,
                        "status": "delayed" if eta - sched > ON_TIME_MIN else "on_time"})
        out.sort(key=lambda x: x["eta_min"])
        return out[:limit]

    # --- прогноз пассажиропотока ----------------------------------------------------
    def forecast(self, route: Route, start_hour: int | None = None, hours: int = 6,
                 when: datetime | None = None, weekday: int | None = None) -> list[dict]:
        t = when or now_local()
        wd = t.weekday() if weekday is None else weekday
        h0 = t.hour if start_hour is None else start_hour
        h0 = min(max(h0, 6), 23)
        prev = self.history_value(route, wd, max(h0 - 1, 6))
        rows_out = []
        for h in range(h0, min(h0 + hours, 24)):
            lag_week = self.history_value(route, wd, h)
            row = {"route_id": route.id, "hour": h, "weekday": wd, "is_holiday": 0,
                   "month": t.month, "lag_week": lag_week, "lag_hour": prev, **self.weather}
            pax = self.predictor.predict_flow([row])[0]
            rows_out.append({"hour": h, "forecast": pax, "week_ago": lag_week})
            prev = pax  # рекурсивный прогноз: следующий час опирается на предсказанный
        return rows_out

    # --- рекомендации -----------------------------------------------------------------
    def generate_recommendations(self, db: Session, start_hour: int | None = None,
                                 weekday: int | None = None) -> list[Recommendation]:
        t = now_local()
        created = []
        # новые рекомендации заменяют устаревшие, по которым решение не принято
        for old in db.scalars(select(Recommendation).where(Recommendation.status == "pending")):
            old.status = "expired"
        for r, geo, states in self.network_state(db, t):
            fc = self.forecast(r, start_hour=start_hour, hours=3, when=t, weekday=weekday)
            recs = recommend_for_route(r.id, r.number, [(f["hour"], f["forecast"]) for f in fc],
                                       len(states), geo.cycle_min, headways(geo, states))
            for rec in recs:
                obj = Recommendation(route_id=rec.route_id, action=rec.action, priority=rec.priority,
                                     load=rec.load, title=rec.title, explanation=rec.explanation,
                                     params=json.dumps(rec.params, ensure_ascii=False))
                db.add(obj)
                created.append(obj)
        db.commit()
        return created

    def apply_recommendation(self, db: Session, rec: Recommendation, username: str) -> str:
        """Выполнение принятой рекомендации: перераспределение автобусов."""
        params = json.loads(rec.params or "{}")
        route = db.get(Route, rec.route_id)
        msg = f"Рекомендация по маршруту №{route.number} принята и передана в выполнение."
        if rec.action in ("add_bus", "reduce_interval"):
            need = int(params.get("add_buses", 1))
            reserve = list(db.scalars(select(Bus).where(Bus.status == "reserve").order_by(Bus.id).limit(need)))
            for b in reserve:
                b.status, b.route_id = "on_line", rec.route_id
            if reserve:
                msg += f" На линию выпущено автобусов: {len(reserve)} ({', '.join(b.plate for b in reserve)})."
            else:
                msg += " Резервных автобусов нет — требуется решение администратора."
        elif rec.action == "increase_interval":
            bus = db.scalars(select(Bus).where(Bus.route_id == rec.route_id, Bus.status == "on_line")
                             .order_by(Bus.id.desc()).limit(1)).first()
            if bus:
                bus.status, bus.route_id = "reserve", None
                msg += f" Автобус {bus.plate} возвращён в резерв."
        elif rec.action == "hold_bus":
            msg += f" Водителю передано указание задержаться на {params.get('hold_min', 2)} мин."
        rec.status, rec.decided_at, rec.decided_by = "accepted", now_local(), username
        db.add(Notification(audience="dispatcher", level="success", text=msg))
        if rec.action in ("add_bus", "reduce_interval"):
            db.add(Notification(audience="passenger", level="info",
                                text=f"На маршруте №{route.number} увеличено количество автобусов."))
        db.commit()
        return msg

    def delay_notifications(self, db: Session) -> list[dict]:
        out = []
        for r, _geo, states in self.network_state(db):
            worst = max(states, key=lambda s: s.delay_min, default=None)
            if worst and worst.delay_min >= DELAY_NOTIFY_MIN:
                out.append({"level": "warning", "route_id": r.id, "number": r.number,
                            "text": f"Автобус №{r.number} задерживается примерно на {worst.delay_min:.0f} мин."})
        return out

"""Первичное наполнение базы данных (выполняется, если база пуста)."""
from __future__ import annotations

import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import Bus, Notification, Route, RouteStop, Schedule, Stop, User
from backend.app.security import hash_password
from backend.app.simulation import RouteGeo
from data.network import BUS_CAPACITY, ROUTES, STOPS

COLORS = ["#2563eb", "#dc2626", "#16a34a", "#9333ea", "#ea580c", "#0891b2", "#ca8a04", "#db2777"]
# доля от потребности в пик: <1 — маршрут будет перегружен, >1 — с запасом
SUPPLY_RATIO = {1: 0.95, 2: 1.10, 3: 1.05, 4: 0.85, 5: 1.20, 6: 0.90, 7: 1.15, 8: 1.30}

DEMO_USERS = [
    ("passenger", "passenger", "passenger", "Демо-пассажир"),
    ("dispatcher", "dispatcher", "dispatcher", "Демо-диспетчер"),
    ("admin", "admin", "admin", "Администратор"),
]


def seed(db: Session) -> None:
    if db.scalar(select(User.id).limit(1)) is not None:
        return
    for username, pwd, role, name in DEMO_USERS:
        db.add(User(username=username, full_name=name, role=role, password_hash=hash_password(pwd)))

    stop_by_id = {}
    for sid, name, lat, lon in STOPS:
        s = Stop(id=sid, name=name, lat=lat, lon=lon)
        db.add(s)
        stop_by_id[sid] = s
    db.flush()

    plate_no = 100
    for rid, number, name, stop_ids, demand in ROUTES:
        r = Route(id=rid, number=number, name=name, base_demand=demand, color=COLORS[(rid - 1) % len(COLORS)])
        db.add(r)
        for seq, sid in enumerate(stop_ids):
            db.add(RouteStop(route_id=rid, stop_id=sid, seq=seq))
        geo = RouteGeo.build(rid, number, [(s, stop_by_id[s].name, stop_by_id[s].lat, stop_by_id[s].lon)
                                           for s in stop_ids])
        need = demand / (60 / geo.cycle_min * BUS_CAPACITY)
        n_buses = max(2, math.ceil(need * SUPPLY_RATIO[rid]))
        for _ in range(n_buses):
            plate_no += 1
            db.add(Bus(plate=f"{plate_no} AB 02", capacity=BUS_CAPACITY, status="on_line", route_id=rid))
        interval = round(geo.cycle_min / n_buses, 1)
        db.add(Schedule(route_id=rid, day_type="weekday", first_departure="06:00",
                        last_departure="23:00", interval_min=interval))
        db.add(Schedule(route_id=rid, day_type="weekend", first_departure="07:00",
                        last_departure="23:00", interval_min=round(interval * 1.3, 1)))
    for k in range(10):
        plate_no += 1
        db.add(Bus(plate=f"{plate_no} AB 02", capacity=BUS_CAPACITY,
                   status="reserve" if k < 7 else "maintenance", route_id=None))
    db.add(Notification(audience="all", level="info",
                        text="Добро пожаловать в SmartTransit! Данные о движении обновляются каждые 15 секунд."))
    db.commit()

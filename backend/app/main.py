"""SmartTransit — REST API (FastAPI) и раздача веб-интерфейса.

Запуск:  uvicorn backend.app.main:app --reload
Документация API:  http://127.0.0.1:8000/docs
"""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import schemas
from backend.app.db import Base, SessionLocal, engine, get_db
from backend.app.models import Bus, Notification, Recommendation, Route, RouteStop, Schedule, Stop, User
from backend.app.security import create_token, decode_token, verify_password
from backend.app.seed import seed
from backend.app.services import TransitService
from backend.app.simulation import now_local
from data.network import route_path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("smarttransit")
ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
ROLE_NAMES = {"passenger": "Пассажир", "dispatcher": "Диспетчер", "admin": "Администратор"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed(db)
    app.state.service = TransitService()
    log.info("SmartTransit запущен: модели загружены, база данных готова")
    yield


app = FastAPI(title="SmartTransit API", version="1.0.0",
              description="AI-система управления общественным транспортом", lifespan=lifespan)


# --- обработка ошибок -----------------------------------------------------------
@app.exception_handler(RequestValidationError)
async def validation_handler(_req: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(x) for x in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": "Некорректные входные данные", "errors": errors})


@app.exception_handler(Exception)
async def unhandled_handler(_req: Request, exc: Exception):
    log.exception("Необработанная ошибка: %s", exc)
    return JSONResponse(status_code=500, content={"detail": "Внутренняя ошибка сервера. Попробуйте позже."})


# --- авторизация -----------------------------------------------------------------
def svc(request: Request) -> TransitService:
    return request.app.state.service


def current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Требуется вход в систему")
    data = decode_token(authorization[7:])
    if not data:
        raise HTTPException(401, "Сессия истекла, войдите снова")
    return data


def require(*roles: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if user["r"] not in roles:
            raise HTTPException(403, "Недостаточно прав для этого действия")
        return user
    return dep


@app.post("/api/auth/login", tags=["auth"])
def login(body: schemas.LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == body.username))
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Неверный логин или пароль")
    if body.role and body.role != user.role:
        raise HTTPException(403, f"У пользователя нет роли «{ROLE_NAMES[body.role]}»")
    return {"token": create_token(user.username, user.role), "role": user.role,
            "username": user.username, "full_name": user.full_name}


@app.get("/api/auth/me", tags=["auth"])
def me(user: dict = Depends(current_user)):
    return {"username": user["u"], "role": user["r"]}


# --- общие данные (все роли) ----------------------------------------------------------
@app.get("/api/health", tags=["system"])
def health(request: Request):
    return {"status": "ok", "models_loaded": hasattr(request.app.state, "service")}


@app.get("/api/stops", tags=["network"])
def list_stops(q: str | None = None, db: Session = Depends(get_db)):
    stmt = select(Stop).order_by(Stop.name)
    if q:
        stmt = stmt.where(Stop.name.ilike(f"%{q}%"))
    return [{"id": s.id, "name": s.name, "lat": s.lat, "lon": s.lon} for s in db.scalars(stmt)]


@app.get("/api/routes", tags=["network"])
def list_routes(db: Session = Depends(get_db)):
    out = []
    for r in TransitService.load_routes(db):
        out.append({"id": r.id, "number": r.number, "name": r.name, "color": r.color,
                    "base_demand": r.base_demand,
                    "stops": [{"id": rs.stop.id, "name": rs.stop.name, "lat": rs.stop.lat, "lon": rs.stop.lon}
                              for rs in r.stops],
                    "path": [[round(lat, 5), round(lon, 5)] for lat, lon in
                             route_path([(rs.stop.id, rs.stop.lat, rs.stop.lon) for rs in r.stops])],
                    "buses_on_line": sum(1 for b in r.buses if b.status == "on_line")})
    return out


@app.get("/api/vehicles", tags=["network"])
def vehicles(service: TransitService = Depends(svc), db: Session = Depends(get_db)):
    out = []
    for r, _geo, states in service.network_state(db):
        for s in states:
            out.append({"bus_id": s.bus_id, "plate": s.plate, "route_id": r.id, "number": r.number,
                        "color": r.color, "lat": s.lat, "lon": s.lon, "delay_min": s.delay_min,
                        "load": s.load_ratio, "direction": s.direction})
    return out


@app.get("/api/stops/{stop_id}/arrivals", tags=["passenger"])
def arrivals(stop_id: int, service: TransitService = Depends(svc), db: Session = Depends(get_db)):
    if not db.get(Stop, stop_id):
        raise HTTPException(404, "Остановка не найдена")
    return service.arrivals(db, stop_id)


@app.get("/api/notifications", tags=["notifications"])
def notifications(user: dict = Depends(current_user), service: TransitService = Depends(svc),
                  db: Session = Depends(get_db)):
    stored = db.scalars(select(Notification).where(or_(Notification.audience == "all",
                                                       Notification.audience == user["r"]))
                        .order_by(Notification.id.desc()).limit(30))
    items = [{"id": n.id, "level": n.level, "text": n.text, "created_at": n.created_at.strftime("%d.%m.%Y %H:%M")}
             for n in stored]
    live = [{"id": None, "level": d["level"], "text": d["text"], "created_at": "сейчас"}
            for d in service.delay_notifications(db)]
    return live + items


@app.post("/api/predict/eta", tags=["ai"])
def predict_eta(body: schemas.EtaQuery, service: TransitService = Depends(svc)):
    eta = service.predictor.predict_eta([body.model_dump()])[0]
    return {"eta_min": eta, "scheduled_min": round(service.predictor.scheduled_minutes(body.distance_km, body.n_stops), 1)}


# --- диспетчер --------------------------------------------------------------------------
DISPATCH = require("dispatcher", "admin")


@app.get("/api/dispatcher/summary", tags=["dispatcher"])
def dispatcher_summary(_u=Depends(DISPATCH), service: TransitService = Depends(svc), db: Session = Depends(get_db)):
    return service.summary(db)


@app.get("/api/routes/{route_id}/forecast", tags=["dispatcher"])
def route_forecast(route_id: int, start_hour: int | None = None, hours: int = 6, weekday: int | None = None,
                   _u=Depends(DISPATCH),
                   service: TransitService = Depends(svc), db: Session = Depends(get_db)):
    if start_hour is not None and not 0 <= start_hour <= 23:
        raise HTTPException(422, "Час должен быть от 0 до 23")
    if weekday is not None and not 0 <= weekday <= 6:
        raise HTTPException(422, "День недели должен быть от 0 (пн) до 6 (вс)")
    if not 1 <= hours <= 18:
        raise HTTPException(422, "Горизонт прогноза — от 1 до 18 часов")
    routes = {r.id: r for r in service.load_routes(db)}
    r = routes.get(route_id)
    if not r:
        raise HTTPException(404, "Маршрут не найден")
    geo = service.geo(r)
    n = sum(1 for b in r.buses if b.status == "on_line")
    from ai.recommender import line_capacity
    cap = line_capacity(n, geo.cycle_min)
    fc = service.forecast(r, start_hour=start_hour, hours=hours, weekday=weekday)
    for f in fc:
        f["load"] = round(f["forecast"] / cap, 2) if cap else None
    return {"route_id": r.id, "number": r.number, "buses_on_line": n,
            "capacity_per_hour": int(cap), "interval_min": round(geo.cycle_min / n, 1) if n else None,
            "points": fc}


def rec_dict(r: Recommendation) -> dict:
    return {"id": r.id, "route_id": r.route_id, "number": r.route.number if r.route else None,
            "action": r.action, "priority": r.priority, "load": r.load, "title": r.title,
            "explanation": r.explanation, "params": json.loads(r.params or "{}"), "status": r.status,
            "created_at": r.created_at.strftime("%d.%m.%Y %H:%M"),
            "decided_by": r.decided_by}


@app.post("/api/recommendations/generate", tags=["dispatcher"])
def generate(start_hour: int | None = None, weekday: int | None = None, _u=Depends(DISPATCH),
             service: TransitService = Depends(svc), db: Session = Depends(get_db)):
    if start_hour is not None and not 0 <= start_hour <= 23:
        raise HTTPException(422, "Час должен быть от 0 до 23")
    if weekday is not None and not 0 <= weekday <= 6:
        raise HTTPException(422, "День недели должен быть от 0 (пн) до 6 (вс)")
    created = service.generate_recommendations(db, start_hour=start_hour, weekday=weekday)
    return {"created": len(created), "items": [rec_dict(r) for r in created]}


@app.get("/api/recommendations", tags=["dispatcher"])
def recommendations(status: str | None = "pending", _u=Depends(DISPATCH), db: Session = Depends(get_db)):
    stmt = select(Recommendation).order_by(Recommendation.id.desc()).limit(100)
    if status:
        stmt = stmt.where(Recommendation.status == status)
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted([rec_dict(r) for r in db.scalars(stmt)], key=lambda x: order.get(x["priority"], 3))


@app.post("/api/recommendations/{rec_id}/{decision}", tags=["dispatcher"])
def decide(rec_id: int, decision: str, user=Depends(DISPATCH), service: TransitService = Depends(svc),
           db: Session = Depends(get_db)):
    if decision not in ("accept", "reject"):
        raise HTTPException(404, "Неизвестное действие")
    rec = db.get(Recommendation, rec_id)
    if not rec:
        raise HTTPException(404, "Рекомендация не найдена")
    if rec.status != "pending":
        raise HTTPException(409, "По этой рекомендации уже принято решение")
    if decision == "accept":
        msg = service.apply_recommendation(db, rec, user["u"])
    else:
        rec.status, rec.decided_at, rec.decided_by = "rejected", now_local(), user["u"]
        msg = f"Рекомендация по маршруту №{rec.route.number} отклонена."
        db.add(Notification(audience="dispatcher", level="info", text=msg))
        db.commit()
    return {"status": rec.status, "message": msg}


@app.get("/api/model/metrics", tags=["ai"])
def model_metrics(_u=Depends(DISPATCH)):
    path = ROOT / "models" / "metrics.json"
    if not path.exists():
        raise HTTPException(404, "Метрики ещё не рассчитаны: выполните python -m ai.train")
    return json.loads(path.read_text(encoding="utf-8"))


@app.put("/api/weather", tags=["dispatcher"])
def set_weather(body: schemas.WeatherIn, _u=Depends(DISPATCH), service: TransitService = Depends(svc)):
    return service.set_weather(body.temp, body.precip)


# --- администратор: CRUD -------------------------------------------------------------------
ADMIN = require("admin")


def bus_dict(b: Bus) -> dict:
    return {"id": b.id, "plate": b.plate, "capacity": b.capacity, "status": b.status, "route_id": b.route_id,
            "route_number": b.route.number if b.route else None,
            "updated_at": b.updated_at.strftime("%d.%m.%Y %H:%M") if b.updated_at else None}


@app.get("/api/admin/buses", tags=["admin"])
def admin_buses(_u=Depends(ADMIN), db: Session = Depends(get_db)):
    return [bus_dict(b) for b in db.scalars(select(Bus).order_by(Bus.id))]


def _check_bus(body: schemas.BusIn, db: Session):
    if body.route_id is not None and not db.get(Route, body.route_id):
        raise HTTPException(422, "Указанный маршрут не существует")
    if body.status == "on_line" and body.route_id is None:
        raise HTTPException(422, "Для автобуса на линии нужно указать маршрут")


@app.post("/api/admin/buses", status_code=201, tags=["admin"])
def create_bus(body: schemas.BusIn, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    _check_bus(body, db)
    bus = Bus(**body.model_dump())
    db.add(bus)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Автобус с таким госномером уже есть")
    db.refresh(bus)
    return bus_dict(bus)


@app.put("/api/admin/buses/{bus_id}", tags=["admin"])
def update_bus(bus_id: int, body: schemas.BusIn, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    bus = db.get(Bus, bus_id)
    if not bus:
        raise HTTPException(404, "Автобус не найден")
    _check_bus(body, db)
    for k, v in body.model_dump().items():
        setattr(bus, k, v)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Автобус с таким госномером уже есть")
    db.refresh(bus)
    return bus_dict(bus)


@app.delete("/api/admin/buses/{bus_id}", status_code=204, tags=["admin"])
def delete_bus(bus_id: int, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    bus = db.get(Bus, bus_id)
    if not bus:
        raise HTTPException(404, "Автобус не найден")
    db.delete(bus)
    db.commit()


@app.post("/api/admin/stops", status_code=201, tags=["admin"])
def create_stop(body: schemas.StopIn, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    s = Stop(**body.model_dump())
    db.add(s)
    db.commit()
    return {"id": s.id, **body.model_dump()}


@app.put("/api/admin/stops/{stop_id}", tags=["admin"])
def update_stop(stop_id: int, body: schemas.StopIn, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    s = db.get(Stop, stop_id)
    if not s:
        raise HTTPException(404, "Остановка не найдена")
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    db.commit()
    return {"id": s.id, **body.model_dump()}


@app.delete("/api/admin/stops/{stop_id}", status_code=204, tags=["admin"])
def delete_stop(stop_id: int, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    s = db.get(Stop, stop_id)
    if not s:
        raise HTTPException(404, "Остановка не найдена")
    used = db.scalars(select(RouteStop).where(RouteStop.stop_id == stop_id)).first()
    if used:
        raise HTTPException(409, "Остановка входит в маршрут — сначала уберите её из маршрута")
    db.delete(s)
    db.commit()


def _set_route_stops(route: Route, stop_ids: list[int], db: Session):
    for sid in stop_ids:
        if not db.get(Stop, sid):
            raise HTTPException(422, f"Остановка {sid} не существует")
    route.stops.clear()
    db.flush()
    for seq, sid in enumerate(stop_ids):
        route.stops.append(RouteStop(stop_id=sid, seq=seq))


@app.post("/api/admin/routes", status_code=201, tags=["admin"])
def create_route(body: schemas.RouteIn, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    if db.scalar(select(Route).where(Route.number == body.number)):
        raise HTTPException(409, "Маршрут с таким номером уже есть")
    r = Route(number=body.number, name=body.name, base_demand=body.base_demand, color=body.color)
    db.add(r)
    db.flush()
    _set_route_stops(r, body.stop_ids, db)
    db.commit()
    return {"id": r.id, **body.model_dump()}


@app.put("/api/admin/routes/{route_id}", tags=["admin"])
def update_route(route_id: int, body: schemas.RouteIn, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    r = db.get(Route, route_id)
    if not r:
        raise HTTPException(404, "Маршрут не найден")
    other = db.scalar(select(Route).where(Route.number == body.number, Route.id != route_id))
    if other:
        raise HTTPException(409, "Маршрут с таким номером уже есть")
    r.number, r.name, r.base_demand, r.color = body.number, body.name, body.base_demand, body.color
    _set_route_stops(r, body.stop_ids, db)
    db.commit()
    return {"id": r.id, **body.model_dump()}


@app.delete("/api/admin/routes/{route_id}", status_code=204, tags=["admin"])
def delete_route(route_id: int, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    r = db.get(Route, route_id)
    if not r:
        raise HTTPException(404, "Маршрут не найден")
    for b in list(r.buses):
        b.route_id, b.status = None, "reserve"
    for s in db.scalars(select(Schedule).where(Schedule.route_id == route_id)):
        db.delete(s)
    for rec in db.scalars(select(Recommendation).where(Recommendation.route_id == route_id)):
        db.delete(rec)
    db.delete(r)
    db.commit()


def sched_dict(s: Schedule, numbers: dict) -> dict:
    return {"id": s.id, "route_id": s.route_id, "route_number": numbers.get(s.route_id), "day_type": s.day_type,
            "first_departure": s.first_departure, "last_departure": s.last_departure, "interval_min": s.interval_min}


@app.get("/api/admin/schedules", tags=["admin"])
def list_schedules(_u=Depends(ADMIN), db: Session = Depends(get_db)):
    numbers = {r.id: r.number for r in db.scalars(select(Route))}
    return [sched_dict(s, numbers) for s in db.scalars(select(Schedule).order_by(Schedule.route_id, Schedule.day_type))]


@app.post("/api/admin/schedules", status_code=201, tags=["admin"])
def create_schedule(body: schemas.ScheduleIn, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    if not db.get(Route, body.route_id):
        raise HTTPException(422, "Указанный маршрут не существует")
    if body.first_departure >= body.last_departure:
        raise HTTPException(422, "Первый рейс должен быть раньше последнего")
    s = Schedule(**body.model_dump())
    db.add(s)
    db.commit()
    return sched_dict(s, {r.id: r.number for r in db.scalars(select(Route))})


@app.put("/api/admin/schedules/{sid}", tags=["admin"])
def update_schedule(sid: int, body: schemas.ScheduleIn, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    s = db.get(Schedule, sid)
    if not s:
        raise HTTPException(404, "Расписание не найдено")
    if body.first_departure >= body.last_departure:
        raise HTTPException(422, "Первый рейс должен быть раньше последнего")
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    db.commit()
    return sched_dict(s, {r.id: r.number for r in db.scalars(select(Route))})


@app.delete("/api/admin/schedules/{sid}", status_code=204, tags=["admin"])
def delete_schedule(sid: int, _u=Depends(ADMIN), db: Session = Depends(get_db)):
    s = db.get(Schedule, sid)
    if not s:
        raise HTTPException(404, "Расписание не найдено")
    db.delete(s)
    db.commit()


# --- веб-интерфейс ----------------------------------------------------------------------------
if FRONTEND.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND / "index.html")

"""Схемы входных данных API (валидация Pydantic)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=100)
    role: Literal["passenger", "dispatcher", "admin"] | None = None


class BusIn(BaseModel):
    plate: str = Field(min_length=2, max_length=20)
    capacity: int = Field(default=85, ge=10, le=300)
    status: Literal["on_line", "reserve", "maintenance"] = "reserve"
    route_id: int | None = None


class StopIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    lat: float = Field(ge=43.0, le=43.5)
    lon: float = Field(ge=76.6, le=77.2)


class RouteIn(BaseModel):
    number: str = Field(min_length=1, max_length=10)
    name: str = Field(min_length=2, max_length=100)
    base_demand: int = Field(default=400, ge=0, le=5000)
    color: str = Field(default="#2563eb", pattern=r"^#[0-9a-fA-F]{6}$")
    stop_ids: list[int] = Field(min_length=2)


class ScheduleIn(BaseModel):
    route_id: int
    day_type: Literal["weekday", "weekend"] = "weekday"
    first_departure: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    last_departure: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    interval_min: float = Field(gt=0, le=120)


class WeatherIn(BaseModel):
    temp: float = Field(ge=-40, le=50)
    precip: Literal[0, 1, 2]


class EtaQuery(BaseModel):
    """Прямой запрос к модели ETA (для тестирования и интеграций)."""
    route_id: int = Field(ge=1)
    hour: int = Field(ge=0, le=23)
    weekday: int = Field(ge=0, le=6)
    from_seq: int = Field(ge=0)
    n_stops: int = Field(ge=1, le=50)
    distance_km: float = Field(gt=0, le=100)
    current_delay_min: float = Field(default=0, ge=-10, le=120)
    temp: float = Field(default=10, ge=-40, le=50)
    precip: Literal[0, 1, 2] = 0

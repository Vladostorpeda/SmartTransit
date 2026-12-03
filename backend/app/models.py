"""Структура базы данных SmartTransit (ORM SQLAlchemy).

users ─┐
       └─ (роль: passenger | dispatcher | admin)
routes 1─* route_stops *─1 stops
routes 1─* buses
routes 1─* schedules
routes 1─* recommendations
notifications (адресуются роли)
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db import Base
from backend.app.simulation import now_local


def now() -> datetime:
    return now_local()


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(100), default="")
    role: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(200))


class Stop(Base):
    __tablename__ = "stops"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)


class Route(Base):
    __tablename__ = "routes"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    base_demand: Mapped[int] = mapped_column(Integer, default=500)
    color: Mapped[str] = mapped_column(String(10), default="#2563eb")
    stops: Mapped[list["RouteStop"]] = relationship(
        back_populates="route", order_by="RouteStop.seq", cascade="all, delete-orphan")
    buses: Mapped[list["Bus"]] = relationship(back_populates="route")


class RouteStop(Base):
    __tablename__ = "route_stops"
    __table_args__ = (UniqueConstraint("route_id", "seq"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"))
    stop_id: Mapped[int] = mapped_column(ForeignKey("stops.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    route: Mapped[Route] = relationship(back_populates="stops")
    stop: Mapped[Stop] = relationship()


class Bus(Base):
    __tablename__ = "buses"
    id: Mapped[int] = mapped_column(primary_key=True)
    plate: Mapped[str] = mapped_column(String(20), unique=True)
    capacity: Mapped[int] = mapped_column(Integer, default=85)
    status: Mapped[str] = mapped_column(String(20), default="on_line")  # on_line | reserve | maintenance
    route_id: Mapped[int | None] = mapped_column(ForeignKey("routes.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    route: Mapped[Route | None] = relationship(back_populates="buses")


class Schedule(Base):
    __tablename__ = "schedules"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"))
    day_type: Mapped[str] = mapped_column(String(10), default="weekday")  # weekday | weekend
    first_departure: Mapped[str] = mapped_column(String(5), default="06:00")
    last_departure: Mapped[str] = mapped_column(String(5), default="23:00")
    interval_min: Mapped[float] = mapped_column(Float, default=10)


class Recommendation(Base):
    __tablename__ = "recommendations"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(30))
    priority: Mapped[str] = mapped_column(String(10))
    load: Mapped[float] = mapped_column(Float)
    title: Mapped[str] = mapped_column(String(200))
    explanation: Mapped[str] = mapped_column(Text)
    params: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | accepted | rejected
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    route: Mapped[Route] = relationship()


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    audience: Mapped[str] = mapped_column(String(20), default="all")  # all | passenger | dispatcher | admin
    level: Mapped[str] = mapped_column(String(10), default="info")    # info | warning | success
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

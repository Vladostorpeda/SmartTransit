"""Загрузка обученных моделей и инференс.

Модели загружаются один раз при старте сервиса (подраздел 2.3 отчёта).
Если файлов моделей нет — они обучаются автоматически.
"""
from __future__ import annotations

import logging
from pathlib import Path

import joblib
import pandas as pd

from ai.features import ETA_FEATURES, FLOW_FEATURES
from data.network import PEAK_HOURS

log = logging.getLogger("smarttransit.ai")
MODELS = Path(__file__).resolve().parent.parent / "models"
FREE_SPEED_KMH = 24.0
DWELL_MIN = 0.6


class Predictor:
    def __init__(self, models_dir: Path = MODELS):
        eta_path, flow_path = models_dir / "eta_model.joblib", models_dir / "flow_model.joblib"
        if not (eta_path.exists() and flow_path.exists()):
            log.warning("Модели не найдены — запускаю обучение (≈30 с)…")
            from ai.train import main as train_main
            train_main()
        self.eta_model = joblib.load(eta_path)
        self.flow_model = joblib.load(flow_path)

    # --- ETA -------------------------------------------------------------
    @staticmethod
    def scheduled_minutes(distance_km: float, n_stops: int) -> float:
        return distance_km / FREE_SPEED_KMH * 60 * 1.25 + DWELL_MIN * n_stops

    def predict_eta(self, rows: list[dict]) -> list[float]:
        """rows: словари с ключами route_id, hour, weekday, from_seq, n_stops,
        distance_km, current_delay_min, temp, precip."""
        if not rows:
            return []
        df = pd.DataFrame(rows)
        df["is_peak"] = df["hour"].isin(PEAK_HOURS).astype(int)
        df["scheduled_min"] = [self.scheduled_minutes(d, n) for d, n in zip(df["distance_km"], df["n_stops"])]
        pred = self.eta_model.predict(df[ETA_FEATURES])
        return [max(0.5, round(float(p), 1)) for p in pred]

    # --- Пассажиропоток --------------------------------------------------
    def predict_flow(self, rows: list[dict]) -> list[int]:
        """rows: route_id, hour, weekday, is_holiday, month, temp, precip, lag_week, lag_hour."""
        if not rows:
            return []
        df = pd.DataFrame(rows)
        df["is_weekend"] = (df["weekday"] >= 5).astype(int)
        df["is_peak"] = df["hour"].isin(PEAK_HOURS).astype(int)
        pred = self.flow_model.predict(df[FLOW_FEATURES])
        return [max(0, int(round(float(p)))) for p in pred]

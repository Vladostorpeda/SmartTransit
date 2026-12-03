"""Метрики качества из подраздела 1.8.1: MAE, RMSE, MAPE."""
from __future__ import annotations

import numpy as np


def mae(y, p) -> float:
    y, p = np.asarray(y, float), np.asarray(p, float)
    return float(np.mean(np.abs(y - p)))


def rmse(y, p) -> float:
    y, p = np.asarray(y, float), np.asarray(p, float)
    return float(np.sqrt(np.mean((y - p) ** 2)))


def mape(y, p) -> float:
    """MAPE в процентах; нулевые фактические значения исключаются."""
    y, p = np.asarray(y, float), np.asarray(p, float)
    mask = y != 0
    return float(np.mean(np.abs((y[mask] - p[mask]) / y[mask])) * 100)


def report(y, p) -> dict:
    return {"MAE": round(mae(y, p), 3), "RMSE": round(rmse(y, p), 3), "MAPE": round(mape(y, p), 2)}

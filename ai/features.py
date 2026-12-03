"""Единые списки признаков для обучения и для работы сервиса.

Один и тот же список используется в ai/train.py и ai/predictor.py, что
исключает расхождение форматов данных между обучением и инференсом
(подраздел 2.3 отчёта).
"""

ETA_FEATURES = [
    "route_id", "hour", "weekday", "is_peak", "from_seq", "n_stops",
    "distance_km", "scheduled_min", "current_delay_min", "temp", "precip",
]
ETA_TARGET = "travel_min"

FLOW_FEATURES = [
    "route_id", "hour", "weekday", "is_weekend", "is_holiday", "is_peak",
    "month", "temp", "precip", "lag_week", "lag_hour",
]
FLOW_TARGET = "passengers"

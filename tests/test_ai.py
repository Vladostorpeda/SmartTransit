"""Тесты ИИ-модуля: качество моделей, метрики, экспертная система."""
import json
from pathlib import Path

import pytest

from ai.metrics import mae, mape, rmse
from ai.predictor import Predictor
from ai.recommender import line_capacity, recommend_for_route

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def predictor():
    return Predictor()


def test_metrics_formulas():
    y, p = [10, 20, 30], [12, 18, 30]
    assert mae(y, p) == pytest.approx(4 / 3)
    assert rmse(y, p) == pytest.approx((8 / 3) ** 0.5)
    assert mape(y, p) == pytest.approx((0.2 + 0.1 + 0) / 3 * 100)


def test_quality_targets_met():
    """Целевые показатели из подраздела 1.8.1: MAE ETA ≤ 2 мин, MAPE пассажиропотока ≤ 15 %."""
    m = json.loads((ROOT / "models" / "metrics.json").read_text(encoding="utf-8"))
    eta = m["eta"]["models"][m["eta"]["selected"]]
    flow = m["flow"]["models"][m["flow"]["selected"]]
    assert eta["MAE"] <= 2.0
    assert flow["MAPE"] <= 15.0
    # ИИ-модели лучше базовых
    assert eta["MAE"] < m["eta"]["models"]["Расписание (baseline)"]["MAE"]
    assert flow["MAE"] < m["flow"]["models"]["Неделю назад (baseline)"]["MAE"]


def test_eta_monotonic_in_distance(predictor):
    base = dict(route_id=1, hour=12, weekday=2, from_seq=0, current_delay_min=0, temp=10, precip=0)
    short, long_ = predictor.predict_eta([{**base, "n_stops": 1, "distance_km": 1.5},
                                          {**base, "n_stops": 4, "distance_km": 8.0}])
    assert 0 < short < long_


def test_eta_peak_slower_than_night(predictor):
    base = dict(route_id=4, weekday=1, from_seq=0, n_stops=3, distance_km=5.0, current_delay_min=0, temp=10, precip=0)
    peak, night = predictor.predict_eta([{**base, "hour": 18}, {**base, "hour": 22}])
    assert peak > night


def test_flow_peak_higher(predictor):
    base = dict(route_id=6, weekday=1, is_holiday=0, month=11, temp=0, precip=0)
    peak, evening = predictor.predict_flow([{**base, "hour": 18, "lag_week": 740, "lag_hour": 650},
                                            {**base, "hour": 22, "lag_week": 160, "lag_hour": 240}])
    assert peak > evening > 0


def test_recommender_overload():
    recs = recommend_for_route(1, "45", [(17, 600), (18, 800)], buses_on_line=10, cycle_min=100)
    assert recs[0].action == "add_bus" and recs[0].priority == "high"
    assert recs[0].params["add_buses"] >= 1


def test_recommender_normal_load_no_action():
    cap = line_capacity(10, 100)  # 510 пасс./час
    recs = recommend_for_route(1, "45", [(12, int(cap * 0.6))], buses_on_line=10, cycle_min=100)
    assert recs == []


def test_recommender_bunching():
    recs = recommend_for_route(1, "45", [(12, 250)], buses_on_line=10, cycle_min=100,
                               headways_min=[9.0, 1.0, 10.0])
    assert any(r.action == "hold_bus" for r in recs)

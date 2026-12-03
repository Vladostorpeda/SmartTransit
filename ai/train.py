"""Обучение и валидация моделей SmartTransit.

Задача 1 — прогноз времени в пути до остановки (ETA):
    • базовая модель «по расписанию» (scheduled_min);
    • линейная регрессия (Ridge);
    • градиентный бустинг XGBoost — итоговая модель.
Задача 2 — прогноз почасового пассажиропотока маршрута:
    • сезонная наивная модель (то же время неделю назад);
    • случайный лес (RandomForest);
    • многослойный перцептрон (MLP, нейронная сеть).
    Итоговой выбирается модель с наименьшей MAE на тесте.

Разбиение выборки — по времени: последние 14 дней идут в тест, на обучающей
части выполняется кросс-валидация TimeSeriesSplit (5 фолдов). Все
преобразования объединены с моделью в Pipeline, что исключает утечку данных.

Запуск:  python -m ai.train
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.model_selection import TimeSeriesSplit
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBRegressor

from ai.features import ETA_FEATURES, ETA_TARGET, FLOW_FEATURES, FLOW_TARGET
from ai.metrics import report

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
MODELS = ROOT / "models"
TEST_DAYS = 14


def time_split(df: pd.DataFrame):
    df = df.sort_values(["date", "hour"]).reset_index(drop=True)
    cutoff = sorted(df["date"].unique())[-TEST_DAYS]
    return df[df["date"] < cutoff].reset_index(drop=True), df[df["date"] >= cutoff].reset_index(drop=True)


def cv_scores(make_model, X, y, n_splits=5) -> dict:
    """Средняя MAE и её разброс по фолдам TimeSeriesSplit."""
    maes = []
    for tr, va in TimeSeriesSplit(n_splits=n_splits).split(X):
        m = make_model()
        m.fit(X.iloc[tr], y.iloc[tr])
        maes.append(report(y.iloc[va], m.predict(X.iloc[va]))["MAE"])
    return {"cv_MAE_mean": round(float(np.mean(maes)), 3), "cv_MAE_std": round(float(np.std(maes)), 3)}


def by_group(df, y_true, y_pred, col) -> dict:
    tmp = pd.DataFrame({"g": df[col].values, "e": np.abs(np.asarray(y_true) - np.asarray(y_pred))})
    return {str(k): round(float(v), 3) for k, v in tmp.groupby("g")["e"].mean().items()}


def train_eta() -> dict:
    df = pd.read_csv(RAW / "eta_observations.csv")
    train, test = time_split(df)
    Xtr, ytr = train[ETA_FEATURES], train[ETA_TARGET]
    Xte, yte = test[ETA_FEATURES], test[ETA_TARGET]

    results = {"Расписание (baseline)": report(yte, test["scheduled_min"])}

    def ridge():
        return Pipeline([("scale", StandardScaler()), ("model", Ridge(alpha=1.0))])

    def xgb():
        return Pipeline([("model", XGBRegressor(
            n_estimators=400, max_depth=6, learning_rate=0.05, subsample=0.9,
            colsample_bytree=0.9, n_jobs=2, random_state=42))])

    best, best_name = None, None
    for name, make in [("Ridge-регрессия", ridge), ("XGBoost", xgb)]:
        t0 = time.perf_counter()
        cv = cv_scores(make, Xtr, ytr)
        model = make().fit(Xtr, ytr)
        fit_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        pred = model.predict(Xte)
        infer_ms = (time.perf_counter() - t1) / len(Xte) * 1000
        results[name] = {**report(yte, pred), **cv, "fit_s": round(fit_s, 2),
                         "infer_ms_per_row": round(infer_ms, 4)}
        if best is None or results[name]["MAE"] < results[best_name]["MAE"]:
            best, best_name, best_pred = model, name, pred

    joblib.dump(best, MODELS / "eta_model.joblib", compress=3)
    importances = {}
    inner = best.named_steps["model"]
    if hasattr(inner, "feature_importances_"):
        importances = {f: round(float(v), 4) for f, v in
                       sorted(zip(ETA_FEATURES, inner.feature_importances_), key=lambda x: -x[1])}
    return {
        "task": "ETA, мин", "train_rows": len(train), "test_rows": len(test),
        "selected": best_name, "models": results,
        "error_by_hour": by_group(test, yte, best_pred, "hour"),
        "error_by_route": by_group(test, yte, best_pred, "route_id"),
        "feature_importance": importances,
    }


def train_flow() -> dict:
    df = pd.read_csv(RAW / "passenger_flow.csv")
    train, test = time_split(df)
    Xtr, ytr = train[FLOW_FEATURES], train[FLOW_TARGET]
    Xte, yte = test[FLOW_FEATURES], test[FLOW_TARGET]

    results = {"Неделю назад (baseline)": report(yte, test["lag_week"])}

    def rf():
        return Pipeline([("model", RandomForestRegressor(
            n_estimators=150, max_depth=12, min_samples_leaf=3, n_jobs=2, random_state=42))])

    def mlp():
        return Pipeline([("scale", StandardScaler()), ("model", MLPRegressor(
            hidden_layer_sizes=(64, 32), learning_rate_init=0.003, max_iter=600,
            early_stopping=True, random_state=42))])

    best, best_name = None, None
    for name, make in [("RandomForest", rf), ("MLP (нейросеть)", mlp)]:
        t0 = time.perf_counter()
        cv = cv_scores(make, Xtr, ytr)
        model = make().fit(Xtr, ytr)
        fit_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        pred = model.predict(Xte)
        infer_ms = (time.perf_counter() - t1) / len(Xte) * 1000
        results[name] = {**report(yte, pred), **cv, "fit_s": round(fit_s, 2),
                         "infer_ms_per_row": round(infer_ms, 4)}
        if best is None or results[name]["MAE"] < results[best_name]["MAE"]:
            best, best_name, best_pred = model, name, pred

    joblib.dump(best, MODELS / "flow_model.joblib", compress=3)
    importances = {}
    inner = best.named_steps["model"]
    if hasattr(inner, "feature_importances_"):
        importances = {f: round(float(v), 4) for f, v in
                       sorted(zip(FLOW_FEATURES, inner.feature_importances_), key=lambda x: -x[1])}
    return {
        "task": "Пассажиропоток, пасс./час", "train_rows": len(train), "test_rows": len(test),
        "selected": best_name, "models": results,
        "error_by_route": by_group(test, yte, best_pred, "route_id"),
        "feature_importance": importances,
    }


def main() -> dict:
    MODELS.mkdir(exist_ok=True)
    if not (RAW / "eta_observations.csv").exists():
        from data.generate_data import main as gen
        gen()
    out = {"trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "eta": train_eta(), "flow": train_flow()}
    (MODELS / "metrics.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    for key in ("eta", "flow"):
        block = out[key]
        print(f"\n== {block['task']} (выбрана: {block['selected']})")
        for name, m in block["models"].items():
            print(f"  {name:28s} MAE={m['MAE']:<8} RMSE={m['RMSE']:<8} MAPE={m['MAPE']}%")
    print(f"\nМодели и метрики сохранены в {MODELS}")
    return out


if __name__ == "__main__":
    main()

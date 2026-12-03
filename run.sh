#!/usr/bin/env bash
# Запуск SmartTransit на macOS / Linux
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi
if [ ! -f .venv/installed.ok ]; then
  .venv/bin/python -m pip install -r requirements.txt && touch .venv/installed.ok
fi
[ -f data/raw/eta_observations.csv ] || .venv/bin/python -m data.generate_data
[ -f models/eta_model.joblib ] || .venv/bin/python -m ai.train
echo "SmartTransit: http://127.0.0.1:8000  (API: /docs)"
exec .venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000

@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Сначала запустите run.bat, он установит зависимости.
  pause
  exit /b 1
)
if not exist "models\eta_model.joblib" ".venv\Scripts\python.exe" -m ai.train
".venv\Scripts\python.exe" -m pytest -v
pause

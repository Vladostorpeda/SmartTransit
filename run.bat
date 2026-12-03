@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title SmartTransit

rem --- поиск Python 3.10+ ---
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [ОШИБКА] Python не найден. Установите Python 3.10 или новее с https://www.python.org/downloads/
  echo          и при установке отметьте "Add python.exe to PATH".
  pause
  exit /b 1
)

rem --- виртуальное окружение и зависимости (один раз) ---
if not exist ".venv\Scripts\python.exe" (
  echo Создаю виртуальное окружение...
  %PY% -m venv .venv || goto :fail
)
set "VPY=.venv\Scripts\python.exe"
if not exist ".venv\installed.ok" (
  echo Устанавливаю зависимости, это займёт 1-3 минуты...
  "%VPY%" -m pip install --upgrade pip >nul
  "%VPY%" -m pip install -r requirements.txt || goto :fail
  echo ok> ".venv\installed.ok"
)

rem --- данные и модели (один раз) ---
if not exist "data\raw\eta_observations.csv" "%VPY%" -m data.generate_data || goto :fail
if not exist "models\eta_model.joblib" (
  echo Обучаю модели ИИ, около 30 секунд...
  "%VPY%" -m ai.train || goto :fail
)

echo.
echo  SmartTransit запускается: http://127.0.0.1:8000
echo  Документация API:          http://127.0.0.1:8000/docs
echo  Остановить сервер: Ctrl+C или закрыть это окно.
echo.
echo  Первый запуск может занять до 1-2 минут: загружаются библиотеки и модели.
echo  Браузер откроется сам, когда сервер будет готов. НЕ закрывайте это окно.
echo.
start "" /b powershell -NoProfile -ExecutionPolicy Bypass -Command "for($i=0;$i -lt 300;$i++){try{Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8000/api/health | Out-Null; Start-Process http://127.0.0.1:8000; break}catch{Start-Sleep -Seconds 1}}"
"%VPY%" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
echo.
echo Сервер остановлен. Если выше есть текст ошибки, сделайте его скриншот.
pause
goto :eof

:fail
echo.
echo [ОШИБКА] Запуск не удался, текст ошибки выше.
pause
exit /b 1

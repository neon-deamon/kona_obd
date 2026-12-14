@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY (
  echo Python wurde nicht gefunden. Bitte von https://www.python.org/downloads/ installieren
  echo und beim Installieren "Add python.exe to PATH" anhaken.
  pause
  exit /b 1
)
if not exist .venv\Scripts\python.exe (
  echo Richte einmalig die Python-Umgebung ein ...
  %PY% -m venv .venv
)
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
rem Optional fuer Bluetooth-LE-Adapter; ohne Internet oder bei Fehlern laeuft die App trotzdem
.venv\Scripts\python.exe -c "import bleak" 2>nul || .venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements-ble.txt 2>nul
.venv\Scripts\python.exe -m konadash %*
pause

@echo off
rem Double-click launcher for Windows. The first run installs everything into this folder.
rem Extra arguments go to ui.py: start-windows.bat --port 9000
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PATH=%PATH%;%~dp0.uv;%USERPROFILE%\.local\bin"
set "UV_UNMANAGED_INSTALL=%~dp0.uv"
set "PYTHONUTF8=1"
rem PowerShell 7 leaves its own module path here, and the built-in powershell.exe then fails to load modules.
set "PSModulePath="

if not exist ui.py (
  echo Сначала распакуйте архив целиком, затем запустите start-windows.bat из распакованной папки.
  pause
  exit /b 1
)

uv --version >nul 2>nul || (
  echo Первый запуск: скачиваю установщик uv.
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
)
uv --version >nul 2>nul || (
  echo Не получилось: uv не скачался. Проверьте интернет и запустите ещё раз.
  pause
  exit /b 1
)

.venv\Scripts\python.exe -c "" >nul 2>nul || (
  echo Первый запуск: ставлю Python и библиотеки, это несколько минут.
  uv venv --python cpython-3.12-windows-x86_64-none --seed --clear .venv
)
uv pip install --python .venv -r requirements.txt || (
  echo Не получилось: библиотеки не установились. Проверьте интернет и запустите ещё раз.
  pause
  exit /b 1
)

echo.
echo Не закрывайте это окно, пока работаете со Сметчиком.
.venv\Scripts\python.exe ui.py %* || pause

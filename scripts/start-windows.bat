@echo off
rem Open Web Controller - double-click launcher for Windows.
rem Creates .venv, installs dependencies only when requirements.txt changes, starts the server
rem and opens the lobby in your browser. Extra arguments are passed through to app.py.
setlocal
cd /d "%~dp0.."
title Open Web Controller

set "PY="
where py >nul 2>nul && (py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && set "PY=py -3")
if not defined PY (
  where python >nul 2>nul && (python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && set "PY=python")
)
if not defined PY (
  echo.
  echo   Python 3.9 or newer was not found.
  echo   1. Download it from https://www.python.org/downloads/
  echo   2. In the installer, tick "Add python.exe to PATH".
  echo   3. Double-click this file again.
  echo.
  start "" https://www.python.org/downloads/
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  %PY% -m venv .venv || (echo Could not create the virtual environment. & pause & exit /b 1)
)

set "STAMP=.venv\owc-requirements.sha256"
for /f "usebackq delims=" %%H in (`.venv\Scripts\python.exe -c "import hashlib; print(hashlib.sha256(open('requirements.txt','rb').read()).hexdigest())"`) do set "HASH=%%H"
set "OLD="
if exist "%STAMP%" set /p OLD=<"%STAMP%"
if not "%OLD%"=="%HASH%" (
  echo Installing dependencies - first run or requirements changed...
  .venv\Scripts\python.exe -m pip install --disable-pip-version-check -q --upgrade pip
  .venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt || (
    echo.
    echo   Installing dependencies failed. Check your internet connection and try again.
    pause
    exit /b 1
  )
  > "%STAMP%" echo %HASH%
)

.venv\Scripts\python.exe app.py %*
if errorlevel 1 pause
endlocal

@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "VENV_PY=.venv\Scripts\python.exe"

echo ============================================================
echo  Project Assistant - local setup
echo ============================================================
if exist "%VENV_PY%" goto :venv_ready

echo [1/4] Creating .venv with Python 3.12 ...
set "PY_CMD="
py -3.12 --version >nul 2>nul
if not errorlevel 1 set "PY_CMD=py -3.12"
if not defined PY_CMD (
  python -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 1)" >nul 2>nul
  if not errorlevel 1 set "PY_CMD=python"
)
if not defined PY_CMD (
  echo [!] Python 3.12 not found.
  echo     Install Python 3.12 x64 from https://www.python.org/downloads/
  echo     and check "Add python.exe to PATH", then rerun setup.cmd.
  echo     Optional: winget install -e --id Python.Python.3.12
  exit /b 1
)
%PY_CMD% -m venv .venv
if not exist "%VENV_PY%" (
  echo [!] Failed to create .venv.
  exit /b 1
)

:venv_ready
echo [2/4] Installing Python dependencies (first run can take several minutes) ...
if defined REUSE_WHEELS (
  echo      Offline wheelhouse: %REUSE_WHEELS%
  "%VENV_PY%" -m pip install --disable-pip-version-check --no-input --no-index --find-links "%REUSE_WHEELS%" -r requirements.txt
  if errorlevel 1 goto :fail
) else (
  echo      Installing CPU-only PyTorch first ...
  "%VENV_PY%" -m pip install --disable-pip-version-check --no-input --index-url https://download.pytorch.org/whl/cpu "torch==2.16.0"
  if errorlevel 1 goto :fail
  echo      Installing remaining requirements ...
  "%VENV_PY%" -m pip install --disable-pip-version-check --no-input -r requirements.txt
  if errorlevel 1 goto :fail
)

echo [3/4] Preparing local config ...
if not exist ".env" (
  if exist ".env.example" (
    copy /Y ".env.example" ".env" >nul
    echo      Created .env from .env.example ^(defaults: evidence mode, no LLM required^).
  )
) else (
  echo      Keeping existing .env.
)

echo [4/4] Preparing local embedding model ...
if exist "data\models\hf\models--BAAI--bge-small-zh-v1.5" (
  echo      Model cache found: data\models\hf
) else (
  echo      Model cache missing; trying to download BAAI/bge-small-zh-v1.5 ...
  "%VENV_PY%" scripts\download_model.py
  if errorlevel 1 (
    echo [!] Embedding model is not ready.
    echo     Offline/intranet: copy a prepared data\models\hf folder here and rerun setup.cmd.
    exit /b 1
  )
)

echo.
echo Setup complete.
echo   1) Start service:  run.cmd
echo   2) Open home:      http://127.0.0.1:8790/
echo   3) Runtime chat:   http://127.0.0.1:8790/assistant
echo   4) Build/config:   http://127.0.0.1:8790/console
echo   5) Guide:          docs\QUICKSTART.md
echo.
echo Optional: copy .env.example to .env and set REUSE_LLM_* for generated answers + knowledge extraction.
exit /b 0

:fail
echo.
echo [!] Setup failed. Read the message above and rerun setup.cmd.
exit /b 1

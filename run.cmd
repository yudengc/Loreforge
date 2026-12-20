@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "HF_HUB_OFFLINE=1"
if not exist ".venv\Scripts\python.exe" (
  echo [!] .venv not found. Run setup.cmd first to install dependencies and prepare the model cache.
  exit /b 1
)
echo Starting Project Assistant (local open-source stack) at http://127.0.0.1:8790
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8790

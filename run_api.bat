@echo off
title SkillBridge API v2 (FastAPI + RAG)
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo ERROR: Python was not found on PATH.
  pause
  exit /b 1
)

echo Installing API dependencies (first run only takes a moment)...
%PY% -m pip install --quiet --disable-pip-version-check -r requirements-api.txt

echo Starting SkillBridge API on http://127.0.0.1:8000  (docs open in your browser)
start "" cmd /c "timeout /t 4 >nul & start http://127.0.0.1:8000/docs"
%PY% -m uvicorn backend.main:app --port 8000
pause

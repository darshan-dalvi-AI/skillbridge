@echo off
title SkillBridge - Build RAG index + run evaluation
cd /d "%~dp0"

echo ============================================================
echo   1) Embeds the 585-document career knowledge base (OpenRouter)
echo   2) Runs the retrieval evaluation (bm25 vs dense vs hybrid)
echo   Uses OPENROUTER_API_KEY from .streamlit\secrets.toml
echo ============================================================
echo.

set "PY="
where py >nul 2>nul && set "PY=py"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo ERROR: Python was not found on PATH.
  pause
  exit /b 1
)

%PY% -m pip install --quiet --disable-pip-version-check requests numpy

echo [1/2] Building the dense index...
%PY% -m rag.build_index
if errorlevel 1 (
  echo.
  echo Index build FAILED - copy the error above and paste it to Claude.
  pause
  exit /b 1
)

echo.
echo [2/2] Running the retrieval evaluation...
%PY% -m rag.eval.run_eval --json rag\eval\report.json

echo.
echo ------------------------------------------------------------
echo  DONE.  Index : rag\index\kb_embeddings.json
echo         Report: rag\eval\report.md
echo  Next: double-click push_fixes.bat to publish both.
echo ------------------------------------------------------------
pause

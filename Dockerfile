# SkillBridge API v2 — FastAPI + hybrid RAG engine
# Build:  docker build -t skillbridge-api .
# Run:    docker run -p 8000:8000 -e OPENROUTER_API_KEY=... skillbridge-api
# Docs:   http://localhost:8000/docs
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

WORKDIR /app

# Dependencies first so code changes don't bust the pip layer
COPY requirements-api.txt .
RUN pip install -r requirements-api.txt

# Application code (secrets, .git, databases and UI-only assets are excluded by .dockerignore)
COPY . .

# Unprivileged user that owns /app (it may write the dense index / SQLite file at runtime)
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/' % os.environ.get('PORT','8000'), timeout=4)" || exit 1

# Render/Fly/Cloud Run inject $PORT; locally it defaults to 8000
CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]

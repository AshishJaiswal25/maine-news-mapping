# The whole site as one service: the interface and the read API that feeds it,
# on one origin. Data comes from a text-free snapshot (python main.py news
# snapshot) baked into the image.

# --- Stage 1: build the interface -----------------------------------------
FROM node:22-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# Empty means "this origin": the page calls the API that served it.
ENV VITE_API_BASE=""
RUN npm run build

# --- Stage 2: the API, serving the built interface ------------------------
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MNEM_ENV=production \
    MNEM_LOG_JSON=true \
    MNEM_FRONTEND_DIST=/app/frontend_dist

WORKDIR /app

COPY requirements-api.txt .
RUN pip install -r requirements-api.txt

COPY src ./src
COPY deploy/snapshot/geo ./data/geo
COPY deploy/snapshot/news.db ./data/news/news.db
COPY --from=frontend /frontend/dist ./frontend_dist

# Run as an unprivileged user; it needs to write only its log directory and
# the snapshot database, which opens its schema on start.
RUN useradd --create-home app && mkdir -p logs && chown -R app /app
USER app

EXPOSE 8000
# Render supplies $PORT. Bind every interface: inside a container 127.0.0.1
# is unreachable from the platform's router.
CMD ["sh", "-c", "uvicorn src.api.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]

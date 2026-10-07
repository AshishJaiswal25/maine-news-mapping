# The read API, as deployed. Serves the map, news and network endpoints from
# a text-free snapshot (python main.py news snapshot) baked into the image.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MNEM_ENV=production \
    MNEM_LOG_JSON=true

WORKDIR /app

COPY requirements-api.txt .
RUN pip install -r requirements-api.txt

COPY src ./src
COPY deploy/snapshot/geo ./data/geo
COPY deploy/snapshot/news.db ./data/news/news.db

# Run as an unprivileged user; it needs to write only its log directory.
RUN useradd --create-home app && mkdir -p logs && chown -R app /app
USER app

EXPOSE 8000
# Render supplies $PORT. Bind every interface: inside a container 127.0.0.1
# is unreachable from the platform's router.
CMD ["sh", "-c", "uvicorn src.api.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]

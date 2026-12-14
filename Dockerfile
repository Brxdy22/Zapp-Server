# Stage 1: build frontend
FROM node:22-slim AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build
# Pre-compress once at build time: served as-is, no per-request gzip
RUN find dist -type f \( -name '*.js' -o -name '*.css' -o -name '*.html' -o -name '*.svg' \) -size +1k -exec gzip -9 -k {} +

# Stage 2: runtime
FROM python:3.12-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 1000 --create-home zapp \
    && mkdir -p /data && chown zapp /data
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/zapp ./zapp
COPY LICENSE THIRD_PARTY_NOTICES.md ./
COPY --from=frontend /src/dist ./dist
ENV DATA_DIR=/data \
    DIST_DIR=/app/dist \
    PORT=8080 \
    PYTHONUNBUFFERED=1
USER zapp
EXPOSE 8080
VOLUME /data
# No curl in the slim image: stdlib probe. /api/health is 200 even when Dispatcharr is down.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT','8080'), timeout=4)" || exit 1
CMD ["python", "-m", "zapp.main"]

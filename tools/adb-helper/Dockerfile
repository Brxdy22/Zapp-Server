# Zapp ADB helper. Pull-based: no ports, talks out to ZAPP_URL (https) and to TVs on the LAN.
FROM python:3.12-alpine@sha256:bc21b0346f531d55bcf3759f1f03df668fa0f0ba6bb1f5fa50f395f9dd680ea7

# adb keeps its key pair in $HOME/.android -> symlink it to the /keys volume.
RUN apk add --no-cache android-tools ca-certificates \
 && addgroup -g 1000 helper \
 && adduser -D -u 1000 -G helper -h /home/helper -s /sbin/nologin helper \
 && mkdir -p /keys /data /config \
 && chown 1000:1000 /keys /data \
 && ln -s /keys /home/helper/.android

COPY helper.py /app/helper.py

# HOME is read-only in the image; the only adb write target is $HOME/.android -> /keys (volume).
# All other writes: /data (volume: heartbeat, tmp APKs, locks) and /tmp (tmpfs, adb server log).
ENV HOME=/home/helper \
    TMPDIR=/tmp \
    DATA_DIR=/data \
    LOCK_DIR=/data/locks \
    TVS_FILE=/config/tvs.json \
    ZAPP_HELPER_TOKEN_FILE=/run/secrets/zapp_helper_token \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER 1000:1000
WORKDIR /data

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import os,sys,time; sys.exit(0 if time.time() - os.stat('/data/heartbeat').st_mtime < 90 else 1)"]

ENTRYPOINT ["python", "/app/helper.py"]

# One image, eight deployables: every service runs this image with a different
# SERVICE_MODULE (see docker-compose.yml). Independently deployable at runtime;
# split into per-service images later without touching code (ADR-0001).
FROM python:3.11-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

COPY pyproject.toml ./
COPY src ./src
RUN pip install ".[postgres,anthropic]"

ENV SERVICE_MODULE=cam.gateway.main:app \
    PORT=8000 \
    CAM_DATA_DIR=/data
VOLUME /data

# Every deployable this image runs (the gateway included) answers GET /healthz with status "ok"
# (cam.common.app_factory, cam.gateway.main). Its own liveness only: the gateway's /health, which
# also probes every backend, would mark the gateway unhealthy while one backend is down. Python's
# own urllib, loopback, no proxy (the retrieval container may carry HTTPS_PROXY).
HEALTHCHECK --interval=15s --timeout=6s --start-period=60s --retries=5 \
  CMD ["python", "-c", "import json,os,sys,urllib.request as u; o=u.build_opener(u.ProxyHandler({})); r=o.open('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8000'), timeout=3); sys.exit(0 if r.status == 200 and json.load(r).get('status') == 'ok' else 1)"]

CMD ["sh", "-c", "uvicorn $SERVICE_MODULE --host 0.0.0.0 --port $PORT"]

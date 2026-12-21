# The backend with Docling and its models BAKED IN, so the image reads scanned pages with no network
# access at run time. Build where the network is available; run anywhere.
#
#   docker build -t finex-backend ./backend
#   docker run -p 8000:8000 -v finex-data:/app/data finex-backend
#
# Nothing is downloaded when the container runs: the models are in /app/models/docling, which
# config.toml's [ocr] docling_models_dir points at, and the Hugging Face client is set offline.
FROM python:3.11-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf

# libgl / glib: OpenCV and the image stack Docling's OCR uses.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
COPY scripts ./scripts
COPY config.toml ./

# CPU-only PyTorch first (the default wheel carries GPU libraries this app never uses).
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchvision \
 && pip install --no-cache-dir -e ".[pdf,docling]"

# The models, fetched once at build time.
RUN python scripts/fetch_docling_models.py --dir /app/models/docling

ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    DOCLING_ARTIFACTS_PATH=/app/models/docling \
    FINEX_DATABASE_URL=sqlite:////app/data/finex.db \
    FINEX_OBJECT_STORE_ROOT=/app/data/object_store
RUN mkdir -p /app/data

EXPOSE 8000
# GET /health answers {"status":"ok","module":"finextract"} (app/main.py). Loopback, no proxy.
HEALTHCHECK --interval=15s --timeout=6s --start-period=90s --retries=5 \
  CMD ["python", "-c", "import json,sys,urllib.request as u; o=u.build_opener(u.ProxyHandler({})); r=o.open('http://127.0.0.1:8000/health', timeout=3); sys.exit(0 if r.status == 200 and json.load(r).get('status') == 'ok' else 1)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# A2UI Catalog Service. Build from the repository root:  docker build -t a2ui-catalog-service .
# No secrets are baked in: configure with CATALOG_* environment variables and mount the keys file and the data volume.
FROM python:3.12-slim

# Version metadata. Pass at build time so every image is traceable to a release and a commit:
#   docker build --build-arg VERSION=1.0.0 --build-arg REVISION=$(git rev-parse --short HEAD) -t a2ui-catalog-service:1.0.0 .
ARG VERSION=0.0.0-dev
ARG REVISION=unknown
LABEL org.opencontainers.image.title="a2ui-catalog-service" \
      org.opencontainers.image.description="A2UI component catalogue service (FastAPI, file-backed, single instance)" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Non-root user; /var/lib/a2ui-catalog is the only writable location (stores + audit log) and must be a volume.
RUN useradd --system --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin catalog \
 && mkdir -p /app/backend /var/lib/a2ui-catalog \
 && chown catalog:catalog /var/lib/a2ui-catalog

WORKDIR /app/backend
COPY backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt
COPY backend/app ./app

ENV CATALOG_DATA_DIR=/var/lib/a2ui-catalog
VOLUME ["/var/lib/a2ui-catalog"]
USER 10001:10001
EXPOSE 8000

# Readiness, not just liveness: unhealthy when a store is corrupted or the data/audit location is not writable.
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=2).status == 200 else 1)"

# One process only: the stores are single-instance (see docs/operations.md). Behind a TLS-terminating proxy.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

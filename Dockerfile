# Production image for the pipeline: `docker run --env-file .env sales-etl run|serve|validate`
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first (pinned lockfile) so this layer is cached between code changes.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY sales_etl/ sales_etl/
COPY sql/ sql/

# Run as an unprivileged user; data/ is meant to be a mounted volume.
RUN useradd --create-home --uid 10001 etl \
    && mkdir -p data/incoming data/archive data/quarantine data/reference \
    && chown -R etl:etl /app/data
USER etl

ENTRYPOINT ["python", "-m", "sales_etl"]
CMD ["serve"]

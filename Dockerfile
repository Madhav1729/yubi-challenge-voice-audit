# Reproducible build: pinned base image tag + fully pinned transitive lockfile installed with --no-deps.
FROM python:3.12.7-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src HYPOTHESIS_STORAGE_DIRECTORY=/tmp/.hypothesis
WORKDIR /app

COPY requirements.lock .
RUN pip install --no-deps -r requirements.lock

COPY policies ./policies
COPY src ./src
COPY tests ./tests
COPY data/holdout ./data/holdout
COPY data/holdout_v2 ./data/holdout_v2
COPY scripts ./scripts

# The image only builds if every unit, edge-case and invariant test passes.
RUN python -m pytest -q -p no:cacheprovider tests

RUN useradd --create-home --uid 10001 auditor && mkdir -p /app/out && chown auditor /app/out
USER auditor

# Default: generate 100k synthetic calls, audit them, score vs labels and holdouts, write out/report.html
CMD ["python", "-m", "voice_audit", "demo", "--n", "100000", "--out", "out"]

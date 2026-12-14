# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
# The console, read-only, as a non-root user. Reference data is the committed slice (data/eu); workspaces live in /tmp.
# Model calls are off in the image (PIF_MODEL_CALLS=0): drafts are written by rules; the fake-model cassettes replay.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PIF_HOME=/app PIF_DB=/tmp/pif.sqlite PIF_MODEL_CALLS=0 PORT=8165 FORWARDED_ALLOW_IPS=127.0.0.1
WORKDIR /app
COPY requirements.lock pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir -c requirements.lock . && useradd -u 10001 -m pif
COPY data/eu ./data/eu
COPY evals/results/latest.json ./evals/results/latest.json
COPY evals/cassettes ./evals/cassettes
USER 10001
EXPOSE 8165
HEALTHCHECK --interval=30s --timeout=3s --start-period=40s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8165/health').status==200 else 1)"
CMD ["sh", "-c", "uvicorn 'pifdesk.web:create_app' --factory --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips=${FORWARDED_ALLOW_IPS}"]

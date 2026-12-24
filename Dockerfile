# SPDX-License-Identifier: Apache-2.0
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ESTCHECK_HOME=/data

# Install OpenSSL and CA certificates for RFC 3161 timestamping and verification.
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Create an unprivileged runtime user and persistent data directory.
RUN useradd --create-home --uid 10001 estcheck \
    && mkdir -p /app /data \
    && chown -R estcheck:estcheck /app /data

WORKDIR /app

COPY pyproject.toml LICENSE NOTICE README.md ./
COPY estcheck ./estcheck
COPY ledger.py verify_export.py check.py ./
COPY site ./site
COPY offers ./offers
COPY packaging ./packaging
COPY ops ./ops
COPY docs/openapi.json ./docs/openapi.json

RUN pip install --no-cache-dir . \
    && chown -R estcheck:estcheck /app

USER estcheck
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/live', timeout=3)" || exit 1

ENTRYPOINT ["estcheck"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8080"]

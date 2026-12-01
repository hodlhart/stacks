# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LIBRARY_ROOT=/var/lib/stacks \
    STACKS_TOKENS=/etc/stacks/tokens.json \
    STACKS_AUDIT=/var/log/stacks/ingest.jsonl \
    STACKS_PORT=8765

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt

COPY bin/ ./bin/

RUN useradd --system --uid 10001 --home-dir /var/lib/stacks \
        --shell /usr/sbin/nologin stacks \
 && mkdir -p /var/lib/stacks /var/log/stacks /etc/stacks \
 && chown -R stacks:stacks /var/lib/stacks /var/log/stacks /etc/stacks \
 && chmod 755 /app/bin/lib /app/bin/lib-remote /app/bin/libserver.py /app/bin/stacks-token \
 && ln -s /app/bin/stacks-token /usr/local/bin/stacks-token \
 && ln -s /app/bin/lib /usr/local/bin/lib \
 && ln -s /app/bin/lib-remote /usr/local/bin/lib-remote \
 && ln -s /app/bin/libserver.py /usr/local/bin/libserver

USER stacks

VOLUME ["/var/lib/stacks", "/etc/stacks", "/var/log/stacks"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=3).status == 200 else 1)"

CMD ["python", "-m", "uvicorn", "libserver:app", "--host", "0.0.0.0", "--port", "8765", "--app-dir", "bin"]

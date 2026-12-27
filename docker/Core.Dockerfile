FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    ASSISTANT_CONFIG=/config/config.json ASSISTANT_DB=/config/sample.sqlite \
    ASSISTANT_HISTORY=/state/history.sqlite
WORKDIR /app
COPY docker/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /state && chown 10001:10001 /state
COPY assistant_core /app/assistant_core
COPY sdk/assistant_lite /app/sdk/assistant_lite
COPY widget /app/widget
USER 10001:10001
RUN python -m assistant_core.schema_import --help > /dev/null && \
    python -m assistant_core.onboard analyze --help > /dev/null && \
    python -c "import assistant_core.dialect, assistant_core.connection_mode" && \
    python -c "import assistant_core.service, assistant_core.proposal, clickhouse_connect, psycopg2, pymysql, sqlglot"
EXPOSE 8080
CMD ["uvicorn","assistant_core.service:create","--factory","--host","0.0.0.0","--port","8080","--no-access-log"]

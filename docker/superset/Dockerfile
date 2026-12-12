FROM apache/superset:6.1.0
# 6.1.0 is a minimal image: add the Trino driver and the Postgres driver for the metadata db
USER root
RUN set -e; \
    PY=$(command -v python); \
    if [ -x /app/.venv/bin/python ]; then PY=/app/.venv/bin/python; fi; \
    if command -v uv >/dev/null 2>&1; then uv pip install --python "$PY" --no-cache "trino>=0.330" psycopg2-binary; \
    else "$PY" -m pip install --no-cache-dir "trino>=0.330" psycopg2-binary; fi; \
    "$PY" -c "import trino, psycopg2; print('drivers ok')"
USER superset

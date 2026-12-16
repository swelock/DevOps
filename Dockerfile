FROM python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_ENGINE=postgresql \
    DATABASE_BACKGROUND_PROBE=1
WORKDIR /app
COPY requirements.txt requirements-lock.txt ./
# Production and staging use PostgreSQL. Retain all other Python runtime libraries.
RUN apk upgrade --no-cache \
    && apk add --no-cache --virtual .campus-rundeps \
       $(apk info -R .python-rundeps | grep '^so:' | grep -v '^so:libsqlite3\.') \
    && apk del .python-rundeps \
    && rm -f /usr/local/lib/python*/lib-dynload/_sqlite3*.so \
    && test -z "$(apk info -e sqlite-libs)" \
    && apk add --no-cache krb5-libs \
    && python -m pip install --no-cache-dir --upgrade pip==26.3 \
    && python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip check \
    && python -m pip uninstall -y setuptools pip \
    && rm -rf /usr/local/lib/python3.12/ensurepip \
    && addgroup -g 10001 campus \
    && adduser -D -H -u 10001 -G campus -s /sbin/nologin campus
COPY campus ./campus
COPY migrations ./migrations
COPY deploy/postgresql/schema.sql ./deploy/postgresql/schema.sql
COPY container/migrate.py ./container/migrate.py
RUN python -c "import campus, campus.migrations, psycopg; assert campus.create_app"
ARG APP_REVISION=lr4
ENV APP_REVISION=$APP_REVISION
LABEL org.opencontainers.image.revision=$APP_REVISION
USER 10001:10001
EXPOSE 8000
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=5s --timeout=4s --start-period=15s --retries=10 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--graceful-timeout", "15", "--timeout", "30", "--error-logfile", "-", "campus:create_app()"]

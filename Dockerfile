FROM python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_ENGINE=postgresql
WORKDIR /app
COPY requirements.txt requirements-lock.txt ./
RUN apk upgrade --no-cache \
    && apk add --no-cache krb5-libs=1.22.3-r0 \
    && python -m pip install --no-cache-dir --upgrade pip==26.3 \
    && python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip uninstall --yes pip \
    && addgroup -g 10001 campus \
    && adduser -D -H -u 10001 -G campus -s /sbin/nologin campus
COPY campus ./campus
COPY migrations ./migrations
COPY deploy/postgresql/schema.sql ./deploy/postgresql/schema.sql
COPY container/migrate.py ./container/migrate.py
ARG APP_REVISION=lr4
LABEL org.opencontainers.image.revision=$APP_REVISION
USER 10001:10001
EXPOSE 8000
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=5s --timeout=4s --start-period=15s --retries=10 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--graceful-timeout", "15", "--timeout", "30", "--access-logfile", "-", "--error-logfile", "-", "campus:create_app()"]

FROM python:3.15.3-slim-bookworm AS build
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt
COPY . .

FROM python:3.15.3-slim-bookworm
WORKDIR /app
# hadolint ignore=DL3008
RUN groupadd -r app && useradd -r -g app app \
    && apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build --chown=app:app /install /usr/local/
COPY --from=build --chown=app:app /app /app

USER app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
  CMD curl -f http://localhost:8080/health || exit 1
# CMD ["python", "wsgi.py"] for development
CMD ["gunicorn", "-b", "0.0.0.0:8080", "--workers", "2", "--timeout", "30", "wsgi:app"]
#better for production and deeling with multiple requests
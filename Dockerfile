# Artisan OS: one small image that serves the API and the web page.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARTISAN_DB=/data/artisan.db

WORKDIR /app

# Dependencies first, so editing code does not reinstall them. requirements.lock pins every
# package with a checksum, so the build is the same every time and never has to search versions.
COPY requirements.lock .
RUN pip install --no-cache-dir --default-timeout=100 --retries=8 --require-hashes -r requirements.lock

COPY api ./api
COPY core ./core
COPY web ./web

# Run as a normal user, with one folder for the database that can be mounted as a volume.
RUN useradd --create-home --uid 10001 artisan \
    && mkdir /data \
    && chown artisan:artisan /data
USER artisan
VOLUME /data

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]

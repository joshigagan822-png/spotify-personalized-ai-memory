FROM python:3.13-slim AS catalog
WORKDIR /build
COPY scripts/index-catalog.py .
RUN python index-catalog.py catalog-index.sqlite

FROM python:3.13-slim
WORKDIR /app
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip uninstall -y setuptools pip
RUN useradd --create-home --uid 1000 app
COPY --chown=app:app . .
COPY --from=catalog --chown=app:app /build/catalog-index.sqlite ./backend/catalog-index.sqlite
RUN mkdir -p runtime && chown app:app runtime
USER app
ENV HOST=0.0.0.0 PORT=8000 PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready',timeout=3)"
CMD ["python", "server.py"]

FROM python:3.15.3-slim
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
COPY requirements.txt .
RUN pip install --no-cache-dir --no-compile -r requirements.txt \
    && pip uninstall -y pip \
    && useradd --uid 10001 --no-create-home memorial \
    && install -d -o memorial -g memorial /data
COPY app app
COPY seed seed
COPY scripts scripts
USER memorial
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]
# One worker: rate limits live in memory. No access log: it would keep visitors' addresses and searches.
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--no-access-log"]

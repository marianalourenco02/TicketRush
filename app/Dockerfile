FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
RUN useradd -r -u 10001 appuser && mkdir -p /tmp/prom && chown appuser /tmp/prom
ENV PROMETHEUS_MULTIPROC_DIR=/tmp/prom
USER appuser
EXPOSE 8000
CMD ["gunicorn", "-c","gunicorn_conf.py", "-w", "2", "--threads", "4", "-b", "0.0.0.0:8000", "app:app"]
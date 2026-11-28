FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv

# OCR для сканов и фото (включается OCR_ENABLED=true): движок и языковые данные. Без них сервис работает как раньше.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ukr tesseract-ocr-rus tesseract-ocr-eng tesseract-ocr-pol \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY db ./db
COPY schema ./schema
COPY scripts ./scripts

# Без root: контейнер не должен владеть файлами и сетью хоста сильнее необходимого
RUN useradd --system --uid 10001 drs && chown -R drs /srv
USER drs

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# Воркер живёт в процессе API (WORKER_ENABLED); для нескольких воркеров — отдельный запуск: python -m app.worker
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

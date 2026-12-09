FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BREWLOG_DB=/data/brewlog.db

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY brewlog ./brewlog
COPY web ./web

# Datenbank liegt im Volume, nicht im Image
VOLUME ["/data"]
EXPOSE 8000

# Nicht als root laufen lassen
RUN useradd --system --uid 10001 brewlog && mkdir -p /data && chown brewlog /data
USER brewlog

CMD ["uvicorn", "brewlog.main:app", "--host", "0.0.0.0", "--port", "8000"]

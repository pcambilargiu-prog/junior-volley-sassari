FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    wget \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN python3 -m playwright install --with-deps chromium

COPY . .

ENV PORT=10000
CMD ["gunicorn", "--bind", "0.0.0.0:10000", "server:app"]

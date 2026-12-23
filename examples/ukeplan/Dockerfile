FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -m tavle && mkdir -p /data && chown tavle /data
USER tavle
ENV TAVLE_DATA=/data PYTHONUNBUFFERED=1
CMD ["gunicorn", "-w", "1", "--threads", "4", "-b", "0.0.0.0:8080", "app:app"]

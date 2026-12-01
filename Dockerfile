# Fidajo public site — Flask + waitress (no private profile / jobs.db required)
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    # Config dir for waitlist/reports (volume-mounted on the host)
    HOME=/data

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends dnsutils \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /data/.config/job-hunt \
    && chmod 700 /data/.config /data/.config/job-hunt

COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ .

EXPOSE 8765

# Password only protects /private; Caddy sends visitors to /
CMD ["python", "scripts/ui.py", "--host", "0.0.0.0", "--port", "8765"]

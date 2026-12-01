FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt requirements-prod.txt ./
RUN pip install --no-cache-dir -r requirements-prod.txt \
    && adduser --system --group --no-create-home tracker

COPY . .
RUN mkdir -p /app/staticfiles \
    && chmod +x /app/deploy/entrypoint.sh \
    && chown -R tracker:tracker /app

USER tracker

EXPOSE 8000

ENTRYPOINT ["/app/deploy/entrypoint.sh"]

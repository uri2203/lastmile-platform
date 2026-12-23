FROM python:3.11.8-slim

ARG CACHEBUST=1

WORKDIR /app

COPY api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY api/ .

RUN chmod +x entrypoint.sh && mkdir -p /data

ENV DATA_DIR=/data
ENV FLASK_ENV=production
# Puerto unico para Docker, docker-compose/nginx (api:5000) y fly.toml (internal_port).
ENV PORT=5000

EXPOSE 5000

CMD ["./entrypoint.sh"]

#!/bin/bash
set -e

# Production entrypoint: schema, superadmin (solo si no existe) y gunicorn.
# Lo usan el Dockerfile (Docker/Fly) y render.yaml (startCommand).
echo "[ENTRYPOINT] Last Mile Delivery - Production Setup"

# Initialize database schema first (creates tables if they don't exist).
# Sin DATABASE_URL en produccion db.py aborta: no se arranca sobre SQLite efimero.
echo "[ENTRYPOINT] Initializing database schema..."
python -c "from db import init_schema; init_schema()"

# Superadmin: se CREA solo si no existe. Su contrasena ya no se reescribe en
# cada arranque (un cambio hecho desde la app duraba solo hasta el proximo
# deploy). Para resetearla a SUPERADMIN_PASS: FORCE_SUPERADMIN_RESET=true.
if [ -n "$SUPERADMIN_USER" ] && [ -n "$SUPERADMIN_PASS" ]; then
    echo "[ENTRYPOINT] Superadmin: $SUPERADMIN_USER (crear si no existe)"
    python create_superadmin.py --if-missing "$SUPERADMIN_USER" "$SUPERADMIN_PASS" || echo "[ENTRYPOINT] WARNING: No se pudo asegurar el superadmin, continuando"
fi

# Start gunicorn.
# 1 worker eventlet (Socket.IO en un solo proceso).
# SIN --max-requests: con un solo worker, reciclarlo cada N requests corta todos
# los websockets y borra lo que vive en memoria del proceso (contadores del rate
# limit sin REDIS_URL, freno de altas publicas, caches de licencia).
echo "[ENTRYPOINT] Starting gunicorn..."
exec gunicorn server:app \
    --bind "0.0.0.0:${PORT:-5000}" \
    --worker-class eventlet \
    --workers 1 \
    --timeout "${GUNICORN_TIMEOUT:-120}" \
    --graceful-timeout 30 \
    --keep-alive 5 \
    --access-logfile - \
    --error-logfile -

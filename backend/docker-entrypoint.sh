#!/bin/sh
# Container entrypoint for the myEasyVFR API.
#   1. Validate the runtime configuration before touching the database
#      (fails fast on a missing/short JWT_SECRET or CORS_ORIGINS='*').
#   2. Apply database migrations once (several uvicorn workers would race).
#   3. Hand over to the CMD (uvicorn by default).
set -e

python -c "from app import settings; settings.jwt_secret(); settings.cors_origins(); settings.admin_emails()"
python -m app.db.migrate

exec "$@"

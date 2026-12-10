#!/bin/sh
set -eu
# Railway mounts volumes at runtime; initialize ownership before dropping privileges.
mkdir -p "$(dirname "$DATABASE_PATH")"
chown voting:voting "$(dirname "$DATABASE_PATH")"
exec runuser -u voting -- python -m uvicorn web.app:app --host 0.0.0.0 --port "${PORT:-8000}" --no-access-log --proxy-headers

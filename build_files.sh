#!/usr/bin/env bash
set -euo pipefail

echo "Creating temporary build environment..."
if command -v uv >/dev/null 2>&1; then
  uv venv /tmp/vercel-build-venv
  PYTHON_BIN="/tmp/vercel-build-venv/bin/python"
  uv pip install --python "$PYTHON_BIN" -r requirements.txt
else
  python3 -m venv /tmp/vercel-build-venv
  PYTHON_BIN="/tmp/vercel-build-venv/bin/python"
  "$PYTHON_BIN" -m pip install -r requirements.txt
fi

echo "Collecting static files..."
"$PYTHON_BIN" manage.py collectstatic --noinput

mkdir -p staticfiles_build
rm -rf staticfiles_build/static
cp -r staticfiles staticfiles_build/static

if [ -n "${DATABASE_URL:-}" ]; then
  echo "Applying database migrations..."
  "$PYTHON_BIN" manage.py migrate --noinput
fi

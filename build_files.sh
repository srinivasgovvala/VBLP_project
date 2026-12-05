#!/usr/bin/env bash
set -euo pipefail

echo "Installing Python dependencies..."
python3 -m pip install -r requirements.txt

echo "Collecting static files..."
python3 manage.py collectstatic --noinput

mkdir -p staticfiles_build
rm -rf staticfiles_build/static
cp -r staticfiles staticfiles_build/static

if [ -n "${DATABASE_URL:-}" ]; then
  echo "Applying database migrations..."
  python3 manage.py migrate --noinput
fi

#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p secrets
if [ ! -f secrets/private.pem ]; then
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out secrets/private.pem
  openssl pkey -in secrets/private.pem -pubout -out secrets/public.pem
fi
# Containers run as an unprivileged UID. Keep the containing directory private on host.
chmod 700 secrets
chmod 644 secrets/private.pem secrets/public.pem
if [ ! -f .env ]; then
  cp .env.example .env
  password=$(openssl rand -hex 24)
  printf '\nDB_PASSWORD=%s\n' "$password" >> .env
  chmod 600 .env
fi
printf 'Local keys and environment ready. Run: docker compose up --build\n'

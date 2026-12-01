#!/usr/bin/env bash
# Sobe o Contábil Inteligente no seu computador (Linux/macOS). Requer Docker.
set -e
cd "$(dirname "$0")/.."
command -v docker >/dev/null || { echo "Instale o Docker: https://docs.docker.com/get-docker/"; exit 1; }
docker compose up -d --build
echo "Aguardando o sistema iniciar..."
for i in $(seq 1 60); do
  if curl -fs http://localhost:${PORTA:-3000}/api/health >/dev/null 2>&1; then
    echo "Pronto: abra http://localhost:${PORTA:-3000}"
    (xdg-open "http://localhost:${PORTA:-3000}" || open "http://localhost:${PORTA:-3000}") >/dev/null 2>&1 || true
    exit 0
  fi
  sleep 2
done
echo "O sistema não respondeu a tempo. Veja os registros com: docker compose logs"

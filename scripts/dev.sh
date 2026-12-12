#!/usr/bin/env bash
set -euo pipefail

CMD="${1:-help}"

case "$CMD" in
  up)
    if [ ! -f .env ] && [ -f .env.example ]; then
      cp .env.example .env
      echo "Creado .env desde .env.example"
    fi
    docker compose up -d --build
    ;;
  up-mock)
    if [ ! -f .env ] && [ -f .env.example ]; then
      cp .env.example .env
      echo "Creado .env desde .env.example"
    fi
    MOCK_LLM=true docker compose up -d --build --no-deps backend frontend
    ;;
  down)
    docker compose down
    ;;
  purge)
    docker compose down -v --remove-orphans
    ;;
  health)
    PORT="${BACKEND_PORT:-8000}"
    curl -fsS "http://127.0.0.1:${PORT}/health"
    echo ""
    ;;
  *)
    echo "Uso: ./scripts/dev.sh {up|up-mock|down|purge|health}"
    exit 1
    ;;
esac

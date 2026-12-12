.PHONY: up up-mock down purge logs health test config

up:
	docker compose up -d --build

up-mock:
	MOCK_LLM=true docker compose up -d --build --no-deps backend frontend

down:
	docker compose down

purge:
	docker compose down -v --remove-orphans

logs:
	docker compose logs -f --tail=100

health:
	@curl -fsS http://127.0.0.1:$${BACKEND_PORT:-8000}/health && echo ""

test:
	docker compose exec backend sh -lc 'PYTHONPATH=/app pytest -q'

config:
	docker compose config -q && echo "docker-compose.yml OK"

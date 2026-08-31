# Smart Bus Optimization -- common tasks. Run `make help` for the list.

PYTHON ?= python3
API    ?= http://127.0.0.1:8000

.PHONY: help install data api up down logs smoke test clean

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	 | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install: ## Install dependencies
	$(PYTHON) -m pip install -r requirements.txt

data: ## Regenerate the full pipeline: raw -> clean -> model -> schedules
	$(PYTHON) src/generate_data.py
	$(PYTHON) src/clean_data.py
	$(PYTHON) src/model.py
	$(PYTHON) src/scheduler.py

api: ## Run the API with auto-reload on :8000
	ADMIN_TOKEN=local-dev-token $(PYTHON) -m uvicorn src.api:app --reload --host 0.0.0.0 --port 8000

up: ## Build and start the Docker stack on :8000
	docker compose up --build

down: ## Stop the Docker stack
	docker compose down

logs: ## Tail Docker logs
	docker compose logs -f

smoke: ## Hit every public API endpoint and report HTTP status codes
	@for p in /health /api/routes /api/state /api/demand /api/schedule /api/kpis; do \
		printf "%-18s %s\n" "$$p" "$$(curl -s -o /dev/null -w '%{http_code}' $(API)$$p)"; \
	done

test: ## Run the test suite
	$(PYTHON) -m pytest -q

clean: ## Remove bytecode and caches
	find . -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	@echo "Cleaned."

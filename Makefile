# Smart Bus Optimization -- common tasks. Run `make help` for the list.

PYTHON ?= python3
API    ?= http://127.0.0.1:8000

.PHONY: help install install-api data api dashboard up down logs smoke clean

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	 | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install: ## Install everything (API + Streamlit)
	$(PYTHON) -m pip install -r requirements.txt

install-api: ## Install API-only dependencies (matches the production image)
	$(PYTHON) -m pip install -r requirements-api.txt

data: ## Regenerate the full pipeline: raw -> clean -> model -> schedules
	$(PYTHON) src/generate_data.py
	$(PYTHON) src/clean_data.py
	$(PYTHON) src/model.py
	$(PYTHON) src/scheduler.py

api: ## Run the API with auto-reload on :8000
	$(PYTHON) -m uvicorn src.api:app --reload --host 0.0.0.0 --port 8000

dashboard: ## Run the Streamlit dashboard on :8501
	$(PYTHON) -m streamlit run src/streamlit_app.py

up: ## Build and start the Docker stack (:8000 API, :8501 Streamlit)
	docker compose up --build

down: ## Stop the Docker stack
	docker compose down

logs: ## Tail Docker logs
	docker compose logs -f

smoke: ## Hit every API endpoint and report HTTP status codes
	@for p in /health /api/routes /api/state /api/demand /api/schedule /api/kpis; do \
		printf "%-18s %s\n" "$$p" "$$(curl -s -o /dev/null -w '%{http_code}' $(API)$$p)"; \
	done

clean: ## Remove bytecode and caches
	find . -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	@echo "Cleaned."

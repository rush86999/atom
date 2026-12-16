# Atom — common tasks for contributors.
# Run `make help` to see everything. These wrap the canonical scripts under
# scripts/ and the E2E suite; no behavior of their own.

# Quote only the default interpreter path: $(CURDIR) may contain spaces, while
# command-line overrides may be commands with their own arguments.
VENV       ?= "$(CURDIR)/backend/venv/bin/python"
PY         ?= $(VENV)
PYTEST     ?= $(VENV) -m pytest
PORT       ?= 8001
FE_PORT    ?= 3001
PYTHONPATH := $(PWD):$(PWD)/backend

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@awk 'BEGIN {FS = ":.*##"; printf "Usage: make \033[36m<target>\033[0m\n\n"} \
	  /^[a-zA-Z_-]+:.*?##/ { printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

# -------------------------------------------------------------------
# Setup
# -------------------------------------------------------------------
.PHONY: setup
setup: ## One-shot dev bootstrap: venv, backend deps, frontend deps, .env
	@bash scripts/quickstart.sh

# -------------------------------------------------------------------
# Run (the FULL app — main_api_app, the real feature surface)
# -------------------------------------------------------------------
.PHONY: backend frontend dev
backend: ## Run the full backend (main_api_app) on :$(PORT)
	ATOM_DEV_FRONTEND_URL="http://localhost:$(FE_PORT)" \
	  bash scripts/start-backend.sh --port $(PORT) --reload

frontend: ## Run the frontend dev server on :$(FE_PORT)
	cd frontend-nextjs && npm run dev -- -p $(FE_PORT)

dev: ## Run backend + frontend together (requires tmux or two terminals)
	@bash scripts/dev.sh

sample: ## Load the documented sample workspace into a running local app
	@$(PY) scripts/load_sample_workspace.py \
	  --backend http://127.0.0.1:$(PORT) \
	  --frontend http://localhost:$(FE_PORT) \
	  --csv sample-workspace/sample_quote.csv

# -------------------------------------------------------------------
# Tests
# -------------------------------------------------------------------
.PHONY: test test-e2e test-backend test-core
test-backend: ## Run the backend unit tests
	TEST_DB=$$(mktemp /tmp/atom-backend-tests-XXXXXX.db); \
	trap 'rm -f "$$TEST_DB"' EXIT; \
	cd backend && TESTING=1 DATABASE_URL="sqlite:///$$TEST_DB" \
	SECRET_KEY="test-secret-key" $(PYTEST) tests/ --ignore=tests/e2e_ui -q --tb=short

# The CI-gated core suite (same 14 files the backend-tests job runs). Keep in
# sync with .github/workflows/ci.yml.
CORE_TEST_FILES := tests/test_integration_http.py tests/test_local_models.py \
  tests/test_routing_feedback_endpoint.py tests/test_phase_integration.py \
  tests/test_response_quality.py tests/test_routing_trainer_integration.py \
  tests/test_routing_db_persistence.py tests/test_round17b_fixes.py \
  tests/test_learning_routing.py tests/test_learning_llm_router.py \
  tests/test_workbook_runtime.py tests/test_canvas_crud.py \
  tests/test_openrouter_provider.py tests/test_provider_wiring.py \
  tests/api/test_a2a_routes.py tests/api/test_sso_oidc_routes.py \
  tests/api/test_scim_routes.py tests/core/test_observability_tracing.py \
  tests/core/test_oracle_and_two_tier_confidence.py

test-core: ## Run the CI-gated core test suite
	cd backend && DATABASE_URL="sqlite:///test_ci.db" SECRET_KEY="ci-test-secret-key" \
	  ENVIRONMENT=development $(PYTEST) $(CORE_TEST_FILES) -q --tb=line

test-e2e: ## Run the E2E journey suite (needs backend on :$(PORT) + frontend on :$(FE_PORT))
	cd backend/tests/e2e_ui && PLAYWRIGHT_NODEJS_PATH=$$(which node) \
	  ../../venv/bin/python -m pytest tests/test_journey_*.py tests/test_user_journey.py -v

test: test-backend ## Alias for the fast backend tests

# -------------------------------------------------------------------
# Docker
# -------------------------------------------------------------------
.PHONY: docker-build docker-run docker-e2e
docker-build: ## Build the dual-app image
	docker build -t atom:latest \
	  --build-arg NEXT_PUBLIC_API_URL=http://localhost:8000 .

docker-run: ## Run the dual-app image (frontend :3000, backend :8000)
	docker run --rm -p 3000:3000 -p 8000:8000 \
	  -e DATABASE_URL="sqlite:///atom.db" \
	  -e SECRET_KEY=$$(openssl rand -base64 32) \
	  -e ENVIRONMENT=development \
	  atom:latest

docker-e2e: ## Bring up the E2E Docker stack (frontend :3001, backend :8001, db :5434)
	@bash scripts/start-e2e-env.sh

docker-e2e-down: ## Tear down the E2E Docker stack
	@bash scripts/stop-e2e-env.sh

# -------------------------------------------------------------------
# DB
# -------------------------------------------------------------------
.PHONY: migrate
migrate: ## Run the SQLite migration helper
	@$(PY) scripts/utils/migrate_db.py

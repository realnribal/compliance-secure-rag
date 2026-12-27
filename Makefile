# compliance-secure-rag — commandes de développement
SHELL := /bin/bash
.DEFAULT_GOAL := help

ROLE ?= analyst
ENGINE ?= native
COMPOSE ?= docker compose

.PHONY: help demo up down ingest dump token lint fmt test test-rls eval fetch-corpus

help: ## Affiche cette aide
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

.env:
	@cp .env.example .env
	@secret=$$(openssl rand -hex 32 2>/dev/null || python3 -c 'import secrets;print(secrets.token_hex(32))'); \
	 sed -i.bak "s/^JWT_SECRET=.*/JWT_SECRET=$$secret/" .env && rm -f .env.bak
	@echo ".env créé avec un JWT_SECRET aléatoire. Ajoutez HF_TOKEN pour le LLM."

demo: .env ## Démarre la stack et affiche l'URL + des jetons de démo
	$(COMPOSE) up -d --build postgres db-roles api
	@echo "Attente de l'API..."
	@for i in $$(seq 1 60); do curl -fsS http://localhost:8000/health >/dev/null 2>&1 && break; sleep 2; done
	@curl -s http://localhost:8000/health || true
	@echo
	@echo "Démo : http://localhost:8000"
	@echo "Docs : http://localhost:8000/docs"
	@for r in analyst auditor admin; do printf "  %-8s %s\n" "$$r" "$$($(COMPOSE) exec -T api compliance-rag-token --role $$r 2>/dev/null)"; done

up: .env ## Démarre tous les services de base (postgres + api)
	$(COMPOSE) up -d --build postgres db-roles api

down: ## Arrête la stack
	$(COMPOSE) --profile langfuse --profile local-llm --profile sso down

fetch-corpus: ## Télécharge les référentiels publics officiels
	bash scripts/fetch_corpus.sh

ingest: ## Ingère le corpus (hors ligne, Docling) dans PostgreSQL
	uv run --extra ingest python -m compliance_rag.ingestion.parse_and_load --manifest data/corpus/manifest.yaml

dump: ## Exporte le corpus pré-ingéré pour le Space Hugging Face
	bash scripts/export_dump.sh

token: ## Génère un JWT de démo (make token ROLE=auditor)
	uv run compliance-rag-token --role $(ROLE)

lint: ## ruff + mypy
	uv run ruff check src tests
	uv run ruff format --check src tests
	uv run mypy

fmt: ## Formate le code
	uv run ruff format src tests
	uv run ruff check --fix src tests

test: ## Tests unitaires (les tests RLS sont ignorés sans TEST_DATABASE_URL)
	uv run pytest -m "not integration"

test-rls: ## Tests d'intégration RLS réels (nécessite TEST_DATABASE_URL et TEST_ADMIN_DATABASE_URL)
	@test -n "$$TEST_DATABASE_URL" || (echo "TEST_DATABASE_URL requis" && exit 1)
	uv run pytest -m integration -v

eval: ## Porte qualité eval-quality-gate contre l'API (HF Router)
	bash scripts/run_eval_gate.sh $(ENGINE)

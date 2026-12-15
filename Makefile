# One-command flows (contract section 10).
# Database work runs inside the app container (see docs/runbook.md: host Python may be blocked
# from loading libpq on Windows). Pure-Python targets use the host unless PY is overridden:
#   make test PY="docker compose run --rm app python"
PY ?= python
RUN ?= docker compose run --rm app python

.PHONY: up migrate seed setup test test-db validate eval eval-sealed serve

up:            ## Postgres (Person 1)
	docker compose up -d --wait db

migrate: up    ## apply db/migrations (Person 1)
	$(RUN) -m app.db migrate

seed: migrate  ## 50k customers / 200k orders (Person 1)
	$(RUN) -m data.generate_store --seed 42
	$(RUN) -m data.load_store --reset

setup: seed

test:
	$(PY) -m pytest -q

test-db: migrate  ## also run the PostgreSQL integration tests
	docker compose run --rm -e EVAL_DB_TESTS=1 app python -m pytest -q

validate:
	$(PY) -m eval.scenarios scenarios/dev/dev_v1.jsonl --set dev
	$(PY) -m eval.scenarios scenarios/sealed/sealed_v1.jsonl --set sealed
	$(PY) -m eval.sealed_guard verify scenarios/sealed/sealed_v1.jsonl

eval: migrate
	$(RUN) -m eval.run_eval --set dev --mode hybrid
	$(RUN) -m eval.run_eval --set dev --mode baseline
	$(PY) -m eval.compare_modes --set dev

# Run ONCE after the code freeze. A second run per mode is refused unless --rerun-reason is given.
eval-sealed: migrate
	$(PY) -m eval.sealed_guard verify scenarios/sealed/sealed_v1.jsonl
	$(RUN) -m eval.run_eval --set sealed --mode hybrid
	$(RUN) -m eval.run_eval --set sealed --mode baseline
	$(PY) -m eval.compare_modes --set sealed

serve: up      ## http://localhost:8000/docs
	docker compose run --rm -p 8000:8000 app python -m uvicorn app.api.main:app --host 0.0.0.0 --port 8000

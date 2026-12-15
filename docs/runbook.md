# Runbook

## First-time setup from a fresh clone (Windows, PowerShell)

Needs only Git and Docker Desktop. No host Python, no `make`, no venv. Every Python
command runs in the `app` container (see the next section for why).

```powershell
git clone https://github.com/Mugil0807/Team60_VHH.git
cd Team60_VHH
cp .env.example .env                              # LLM keys are optional; set LLM_OFFLINE=1 to use the committed cache
docker compose build app                          # once, and again only when requirements.txt changes
docker compose up -d --wait db                    # Postgres 16, waits for the healthcheck
docker compose run --rm app python -m app.db migrate
docker compose run --rm app python -m app.db ping           # expect: db ok
docker compose run --rm app python -m data.generate_store --seed 42   # writes data/out/*.csv (50k customers / 200k orders)
docker compose run --rm app python -m data.load_store --reset         # loads the CSVs into Postgres
docker compose run --rm -e EVAL_DB_TESTS=1 app python -m pytest -q    # all tests incl. PostgreSQL ones; expect 175 passed
```

The `make` targets in the README (`make setup`, `make test-db`, ...) run exactly these
commands. On Windows `make` is usually not installed, so use the commands above.

`EVAL_DB_TESTS=1` is needed for the database tests; without it they are skipped.
Run `data.load_store --reset` before the tests (several tests read the generated store
and skip if it is empty).

### Running a second copy side by side (different project name and port)

Useful to check that the docs work without touching your running database:

```powershell
$env:COMPOSE_PROJECT_NAME = "vhh_fresh"           # separate containers, network and volume
# in .env: POSTGRES_PORT=5433  (host port only; inside Docker the app always uses db:5432)
```

Then run the same commands. Clean up when done: `docker compose down -v`
(removes the containers and the `pgdata` volume of that project only).

## Windows note: run Python through Docker

On some Windows machines an **Application Control policy** blocks unsigned DLLs
and downloaded interpreters. Concretely it blocks `libpq` inside psycopg's binary
wheel (`DLL load failed while importing pq`), so Python on the host cannot talk
to Postgres. It also blocks `uv`-downloaded Pythons.

Fix: run every Python command inside the `app` container (Python 3.11, same
pins as `requirements.txt`) instead of the host:

```powershell
docker compose up -d --wait db
docker compose run --rm app python -m app.db migrate
docker compose run --rm app python -m app.db ping
docker compose run --rm app python -m pytest -q
docker compose run --rm app python -m data.generate_store --seed 42
docker compose run --rm app python -m data.load_store --reset
```

Notes:
- The repo is bind-mounted at `/app`, so code edits are live; rebuild only when
  `requirements.txt` changes (`docker compose build app`). After that, apply
  migrations: `docker compose run --rm app python -m app.db migrate`.
  PostgreSQL integration tests: `make test-db` (sets `EVAL_DB_TESTS=1`).
- If `docker compose build app` fails with `CERTIFICATE_VERIFY_FAILED`, pip
  cannot see PyPI's TLS cert (common on some Windows networks). Rebuild with:
  `$env:PIP_INSTALL_ARGS='--trusted-host pypi.org --trusted-host files.pythonhosted.org'; docker compose build app`
- Inside the container `DATABASE_URL` uses host `db` (set in `docker-compose.yml`),
  not `localhost`. From the host, Postgres is on `localhost:${POSTGRES_PORT}` (5432 by
  default); if you change `POSTGRES_PORT`, change the port in `DATABASE_URL` in `.env` too
  (only host tools such as psql use that value).
- Requirements stay pinned for **Python 3.11** (numpy 1.26.4, psycopg 3.2.3).
  A local `.venv` on Python 3.14 is **not used**: those pins have no 3.14 wheels.
- Seeded data depends on the numpy version, so always generate inside the
  container to get identical data for `--seed 42` on every machine.

## Test, evaluate, serve (Person 3)

```powershell
make test                     # unit tests (no database needed)
make test-db                  # plus the PostgreSQL integration tests, in the container
make validate                 # validate dev + sealed scenario files, verify the sealed hash
make eval                     # dev set: hybrid, baseline, comparison -> eval/reports/
make eval-sealed              # sealed set, ONCE, after the code freeze
make serve                    # API on http://localhost:8000, docs at /docs
```

Sealed set: seal with `python -m eval.sealed_guard seal scenarios/sealed/sealed_v1.jsonl`
right after `python -m scenarios.split`, then commit. Every sealed run is logged in
`eval/sealed_runs.jsonl`; a second run of the same mode needs `--rerun-reason "..."`.

## Web UI (frontend)

The chat UI is a React + TypeScript + Tailwind app in `frontend/`. The API serves its **built**
files from `app/api/static/` at `http://localhost:8000/`, and those built files are committed, so
running or deploying the API needs no Node. Node is only needed to change the UI:

```powershell
cd frontend
npm install
npm run dev      # Vite dev server with hot reload; proxies /v1, /health, /version to the API on :8000
npm run build    # writes the production build straight into ../app/api/static (replaces its contents)
```

After `npm run build`, commit the new `app/api/static/` files together with the `frontend/` change,
otherwise the served UI is stale. If `app/api/static/index.html` is missing, `/` falls back to the
older single-file page `app/api/ui.html`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `NOT INTEGRATED: app.agent.orchestrator ...` from `eval.run_eval` | Person 2's `handle_turn` is not on this branch yet |
| `NOT INTEGRATED: app.db ...` | install requirements, or run through the container (`RUN` in the Makefile) |
| `REFUSED: ... changed after sealing` | the sealed file was edited; restore it from git, put fixes in `sealed_v1_fix.jsonl` |
| `/health` returns `"db": "fail"` | `make up`, wait for the healthcheck, check `DATABASE_URL` |
| LLM 429 / timeouts | Person 2's LLM client moves to the next provider in `LLM_PROVIDERS`; for re-runs use `LLM_OFFLINE=1` with the committed cache |
| migrations out of order | `python -m app.db migrate` applies files in name order, each once; check `schema_migrations` |

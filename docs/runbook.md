# Runbook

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
  `requirements.txt` changes (`docker compose build app`).
- Inside the container `DATABASE_URL` uses host `db` (set in `docker-compose.yml`),
  not `localhost`. From the host, Postgres is still on `localhost:5432`.
- Requirements stay pinned for **Python 3.11** (numpy 1.26.4, psycopg 3.2.3).
  A local `.venv` on Python 3.14 is **not used**: those pins have no 3.14 wheels.
- Seeded data depends on the numpy version, so always generate inside the
  container to get identical data for `--seed 42` on every machine.

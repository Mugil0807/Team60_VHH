# Runbook
## Fresh clone
Install Docker with Compose. Copy .env.example to .env and set POSTGRES_PASSWORD to a new local password. Set NVIDIA_API_KEY to a key authorised for the free NVIDIA endpoint. Set GIT_SHA to the output of git rev-parse HEAD. A reviewer can set AGENT_BACKEND=baseline for a keyless demonstration. Docker reads these variables at startup.

Run docker compose up --build, then open http://localhost:8000. The first run migrates and generates the store. Subsequent runs reuse the PostgreSQL volume. GET /health returns ready once the schema is available. The API reference is at /docs. Recreate the app container after changing configuration.

## Evaluation
Run docker compose exec app python -m pytest -q for integration tests. For live development or sealed runs, use docker compose exec app python -m scripts.evaluate --backend nvidia --split dev or replace dev with sealed. Adjust --workers between 1 and 4 to fit the endpoint quota. The default is one. Each case creates synthetic records in a transaction and rolls back. Smoke and concurrency tests leave small synthetic demo sessions in the test database. Use a dedicated test database for CI.

To copy new results out of the container, run docker compose cp app:/srv/results/. ./results/. For offline scoring from a checkout, run python -m scripts.score data/sealed.jsonl results/nvidia-sealed-v2.csv. Offline scoring compares triples. The evaluation report additionally checks persistent effects inside each scenario transaction.

## Deployment
The intended release uses one Render free Docker web service and a Neon free PostgreSQL database. Once publication is authorised, connect the repository to Render using render.yaml and set DATABASE_URL to the private PostgreSQL connection string with TLS, plus NVIDIA_API_KEY as a secret. Start the release manually. The Docker startup command applies the schema and idempotently generates history before serving. Verify the deployed /health and /version, use a new browser session for a refund and a repeat, and place the verified URL at the top of README. This repository includes no published URL or account credentials.

## Troubleshooting
- Database unavailable: check DATABASE_URL, database readiness and the schema. Inspect the host's service logs.
- NVIDIA unavailable: confirm the configured model has an active free endpoint and the service can reach it. A provider error returns a retryable 503. The browser keeps the request ID for another attempt.
- Returned 409: the same request ID was reused with different message text. Generate a new ID for a new message.
- Judge cannot see a prior case: receipts belong to the browser session that created them. Starting a fresh session isolates the next demonstration.
- To stop Compose and keep the database, run docker compose down. Keep .env and local database credentials outside version control.

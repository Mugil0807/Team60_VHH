# Team60_VHH · Parcel Desk

A customer support resolution agent for the Track C synthetic online store. A browser conversation runs through NVIDIA hosted inference, customer-scoped PostgreSQL lookups and a numbered refund policy. The customer receives a reply, an action receipt and the list of tools that ran. Replaying an eligible ₹799 refund leaves exactly one payment.

## Run

1. Copy `.env.example` to `.env`. Set a local `POSTGRES_PASSWORD` and a server-side `NVIDIA_API_KEY`. The configured model is `nvidia/nemotron-3.5-lightning-30b-a3b`. Set `GIT_SHA` to the output of `git rev-parse HEAD`. For an offline demo set `AGENT_BACKEND=baseline`.
2. From the repository root run `docker compose up --build`. This creates the PostgreSQL schema, loads 200,000 synthetic orders and serves the app.
3. Open [the support desk](http://localhost:8000) or [interactive API docs](http://localhost:8000/docs). Try “Refund order 1042”, then “Refund order 1042 again”. The second receipt references the existing refund. New session creates isolated demo orders.

On the prepared Windows checkout, `.\scripts\local-preview.ps1 -Backend nvidia` uses the private verification database and serves the desk on port 8076. Fresh clones should use Compose.

## Verify

| Task | Command |
|---|---|
| PostgreSQL integration tests and API smoke tests | `docker compose exec app python -m pytest -q` |
| Evaluate the keyword baseline | `docker compose exec app python -m scripts.evaluate --backend baseline --split dev` |
| Evaluate the hosted model | `docker compose exec app python -m scripts.evaluate --backend nvidia --split dev` |
| Run the frozen sealed evaluation | `docker compose exec app python -m scripts.evaluate --backend nvidia --split sealed` |
| Score saved predictions without a key or database | `python -m scripts.score data/sealed.jsonl results/nvidia-sealed-v2.csv` |
| Capture full-size database plans | `docker compose exec app python -m scripts.plans` |

The NVIDIA agent scored **108/120 on development and 49/60 on sealed conversations**. The keyword baseline scored 114/120 and 15/60 respectively. Three sealed NVIDIA requests had provider or output-validation failures. Neither v2 interpreter issued an excess payout on these sets. See [measured results and error analysis](docs/evaluation.md).

## Project guide

- [Three-page store policy](docs/store-policy.pdf) and [version changes](docs/policy.md)
- [Architecture, tool contract, data model and API](docs/architecture.md)
- [Data generation and sealed split](DATA.md)
- [Execution plans on 200,000 orders](docs/query-plans.txt)
- [Setup, deployment and troubleshooting](docs/runbook.md)
- [Known limitations and template compatibility](docs/limitations.md)
- [AI usage and corrections](AI_USAGE.md)

The recent-orders index supports the customer lookup in recency order. The item index supports order-to-line lookup. Existing order and shipment primary keys cover exact-ID queries. The captured before/after plans show the access methods and actual timings.

## Contributions and release

The database workstream is assigned to a teammate. Its handoff includes the SQL in `db/`, the generator in `scripts/seed.py`, the connection and fixture code in `app/store.py`, the transaction contract in `app/workflow.py`, and the captured plans in `docs/query-plans.txt`. The tested reference layer supports end-to-end development while the teammate owns subsequent schema and data changes. Re-run the integration and evaluation commands after integrating those changes.

This implementation was prepared with Codex in the project owner's checkout. The initial repository commit and local scenario freeze appear in Git history. Each team member should record their actual individual contributions before submission.

Deployment configuration is in `render.yaml` and `Dockerfile`. Publication is pending the repository owner's release decision. Before submission, verify the starter-template predictions format, member contributions, hosted URL and deployed commit SHA.

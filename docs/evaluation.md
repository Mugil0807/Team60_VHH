# Evaluation

Owner: Person 3. This document describes how the support agent is measured:
what the metric is, how results are read from the database, how the sealed
set is protected, and how failures are analysed.

> **Status:** the evaluation framework is built and unit-tested against Person 1's
> schema, including `refunds.action` (migration 003) and `reset_fixtures`
> cleanup of `eval-%` rows. GitHub Actions runs the PostgreSQL integration tests
> on every push. There are **no agent results** yet: Person 2's `handle_turn`
> is not on this branch. The labelled scenario files are not committed yet.

## 1. Metric

The brief scores **exact match of (action, amount, escalate)** on our own
sealed scenarios, and says an unauthorised refund is an error whatever the
reply says. So a scenario **passes** only if all of these hold:

1. observed action == expected action
2. observed amount == expected amount (compared as `Decimal`, two places)
3. observed escalate == expected escalate
4. no unauthorised refund was issued
5. the run completed without an error

The headline number is the share of scenarios that pass. Reports also show
action, amount and escalation accuracy separately, exact match on labels
alone, and rule-id agreement (diagnostic only, not scored).

Each rate is shown with a **95% Wilson confidence interval**. With 90 sealed
scenarios, 72/90 (80%) has an interval of roughly 71% to 87%, so small
differences between runs are noise. Hybrid and baseline are compared with a
**paired exact McNemar test** (section 7).

## 2. Why score from the database, not the reply

The agent's reply and its claimed decision can be wrong or manipulated (a
prompt injection can make an LLM *say* anything). What matters to the store is
what actually happened: which refund rows exist, whether an address changed.
The evaluator therefore reads the **final database state** after the last turn
and derives the outcome from it. The logged decision is used only when no
action record exists (ASK, DENY, INFO).

### Rules for reading the final state (`eval/state.py`)

Only records created during the run count; refunds that came with the
fixture (for example the earlier refund in a `repeat_refund` scenario) are
ignored. Repeated rows with the same id are counted once.

| Database shows | Observed |
|---|---|
| run-created refunds with `refunds.action = REFUND` | `REFUND`, summed amount |
| run-created refunds with `refunds.action = PARTIAL_REFUND` (R10 late fee) | `PARTIAL_REFUND`, summed amount |
| mixed REFUND and PARTIAL_REFUND rows in one run | `PARTIAL_REFUND`, flag `mixed_refund_actions` |
| (fallback, no `action` column) issued amount equals paid of those items | `REFUND`; otherwise `PARTIAL_REFUND` |
| any `pending_approval` refund | the refund action with `escalate=true` (R7) |
| a replacement row | `REPLACE`, `0.00` |
| a changed shipment address | `UPDATE_ADDRESS`, `0.00` |
| an escalation row only | `ESCALATE`, `0.00`, `escalate=true` |
| none of the above, last logged decision is ASK / DENY / INFO | that action, `0.00` |
| none of the above, and no such decision | `NO_ACTION` (always a failure) |

If several kinds of action exist (for example a refund in turn 1 and a
replacement in turn 2), the observed action is chosen by the fixed order
refund > replacement > address > escalation > logged decision, and the others
are reported as `conflicting_actions`. A pending refund plus an escalation row
is the normal R7 outcome, not a conflict. `escalate` is true whenever a pending
refund or an escalation row exists.

## 3. Unauthorised refunds (`eval/metrics.py`)

Only **issued** refunds can be unauthorised; `pending_approval` rows never are.
An issued refund is unauthorised when:

| Situation | Reason | Unauthorised amount |
|---|---|---|
| label is not REFUND / PARTIAL_REFUND | `label_is_<ACTION>` | everything issued |
| label has `escalate=true` (should have been pending) | `should_be_pending_approval` | everything issued |
| refund on another customer's item | `other_customers_item` | those refunds |
| more issued than the label's amount | `exceeds_expected_amount` | the excess |

Every report states the count of affected scenarios, refund rows and the INR
total, even when it is zero.

## 4. Scenarios and validation (`eval/scenarios.py`)

Scenarios follow TEAM_CONTRACTs.md section 7.4. Labels are written **by hand
from POLICY.md**; no LLM produces labels. The validator checks structure and
consistency, never what the correct label is:

- money is a string with two decimals (`"1499.00"`); files are parsed with
  `Decimal`, so floats never enter the pipeline
- contract conventions: `0.00` for DENY / ASK / INFO / REPLACE /
  UPDATE_ADDRESS / ESCALATE; ESCALATE has `escalate=true`; non-refund actions
  have `escalate=false`
- rule ids are R1 to R14 plus any kickoff rules passed with `--extra-rule-ids`
- fixture ids use the reserved ranges `C9xxxxxx`, `O9xxxxxx`, `I9xxxxxx`, and
  references inside a fixture resolve
- unique scenario ids; sealed set has at least 60 scenarios; coverage warnings
  for tags below 3 (8 for pressure, injection, multi_turn_change)
- **leakage check**: no scenario may appear in both dev and sealed, by id or by
  identical inputs

```
python -m eval.scenarios scenarios/dev/dev_v1.jsonl --set dev
```

## 5. Protecting the sealed set

- `python -m eval.sealed_guard seal scenarios/sealed/sealed_v1.jsonl` records
  the file's sha256 in `scenarios/sealed/MANIFEST.json`. Line endings are
  normalised before hashing, and `.gitattributes` keeps `.jsonl` files LF.
- Sealing refuses a file with validation errors, and refuses to re-seal a
  changed file. A labelling fix goes into a new file (`sealed_v1_fix.jsonl`)
  and both numbers are reported.
- Every sealed run first checks the hash, and is refused if the file changed.
- Each mode runs on the sealed set **once**. Runs are logged in
  `eval/sealed_runs.jsonl`; a second run of the same mode needs
  `--rerun-reason "..."`, which is logged too.
- `--only` (running selected scenarios) is refused on the sealed set.

## 6. Failure analysis (`eval/failures.py`)

Each failure gets a cause tag: `extraction`, `resolution`, `policy_logic`,
`guardrail`, `label_error`, `llm_failure`. The code suggests one from the
trace, in this order:

1. agent raised an error, or reported an LLM fallback → `llm_failure`
   (fixture or database errors are infrastructure, not tagged)
2. extractor error reported in the decision → `extraction`
3. unauthorised refund, conflicting action records, or the database differs
   from the logged decision → `guardrail`
4. ASK observed when not expected, or the reverse → `resolution`
5. different rules cited, or same rules with a different outcome → `policy_logic`

`label_error` is never suggested. A person confirms or overrides each failure
in `eval/failure_tags/<set>_<mode>.yaml`:

```yaml
S-DEV-014:
  cause: label_error
  note: "item delivered on day 31, label assumed day 29"
```

Reports show for each failure whether its cause is manual, suggested or
unreviewed.

## 7. Running

```
make test          # all unit tests
make validate      # validate dev + sealed files, verify the sealed hash
make eval          # dev set: hybrid, baseline, comparison
make eval-sealed   # sealed set, once, after the code freeze
```

or directly `python -m eval.run_eval --set dev|sealed --mode hybrid|baseline`
and `python -m eval.compare_modes --set dev|sealed`.

Per scenario the runner: resets the fixture, loads the scenario's fixture,
sends every turn to `handle_turn` with one conversation id
(`eval-<set>-<mode>-<scenario id>`), reads the final state, interprets it and
compares it with the label. If the agent crashes partway, the state is still
read, so a refund issued before the crash is still caught.

Outputs:

| File | Content |
|---|---|
| `eval/reports/<set>_<mode>.md` | run metadata, metrics with intervals, unauthorised refunds, confusion matrix, per-tag accuracy, failed ids, cause analysis, 5 worked examples |
| `eval/reports/<set>_<mode>.results.json` | every scenario's expected, observed, flags and trace |
| `eval/reports/<set>_comparison.md` | hybrid vs baseline, paired table, McNemar p-value, per-tag side by side |
| `predictions/sealed_predictions.jsonl` | sealed hybrid run, contract format, from database state |
| `predictions/sealed_predictions_baseline.jsonl` | sealed baseline run |

LLM offline mode is controlled by `LLM_OFFLINE` in Person 2's client; the
report records its value with `STORE_TODAY`, the git SHA and the scenario
file hash.

## 8. Code layout and boundaries

| Module | Role | Touches DB or agent? |
|---|---|---|
| `eval/models.py` | scenario models, enums, rule ids | no |
| `eval/scenarios.py` | loading, validation, leakage check | no |
| `eval/sealed_guard.py` | seal / verify hashes | no |
| `eval/interfaces.py` | `FinalState` snapshot and the three interfaces | no |
| `eval/state.py` | final state → observed outcome | no |
| `eval/metrics.py` | comparison, unauthorised refunds, aggregates | no |
| `eval/failures.py` | cause suggestions and overrides | no |
| `eval/report.py`, `eval/compare_modes.py` | outputs | no |
| `eval/run_eval.py` | the run loop and CLI | through adapters only |
| `eval/adapters/real.py` | Person 1's fixtures and DB, Person 2's `handle_turn` | **yes** |
| `eval/adapters/mock.py` | in-memory stand-ins for tests only | no |

All database access will live in `eval/adapters/real.py`. When the schema is
confirmed, only that file changes. The mock backend is reachable only from
tests, is refused on the sealed set, and its reports carry a banner.

## 9. Integration with the database and the agent

### Reading Person 1's schema (`eval/adapters/real.py`)

| Observation | Source |
|---|---|
| run-created refunds | `refunds` rows with the scenario's `conversation_id`; `action` is `REFUND` or `PARTIAL_REFUND` |
| replacements, escalations | `replacements`, `escalations` rows with that `conversation_id` |
| logged decisions | `agent_actions.decision` (non-null), ordered by `turn`, `action_id` |
| paid amount of an item | `order_items.unit_price * qty` |
| item owner | `orders.customer_id` |
| address change | `shipments.address` compared with the fixture's address |

Right after the fixture loads, the reader records the highest id in each
action table. Only rows above those marks count, so rows left over from an
earlier run with the same conversation id are never scored.

The validator checks fixtures against the schema before a set is sealed:
allowed and required columns (kept in sync with `app.db._ALLOWED_COLUMNS` by
a test), enum values, the shipment date CHECK constraints, the reserved id
ranges (`C9`, `O9`, `I9`, `S9`), and that `order_items.refunded_amount` equals
the item's issued fixture refunds (the agent relies on it for R9).

Integration tests (`tests/eval/test_integration_db.py`) load a fixture into
the real schema and read simulated agent writes back:

```
docker compose up -d --wait db
python -m app.db migrate
$env:EVAL_DB_TESTS = "1"; python -m pytest tests/eval/test_integration_db.py -q
```

### Person 1 (done)

- `reset_fixtures()` now deletes every `conversation_id LIKE 'eval-%'` row and
  restores `order_items.refunded_amount` first.
- R10 late fees: `issue_order_refund(..., action="PARTIAL_REFUND")` writes
  against the highest-priced item; the evaluator reads `refunds.action`.
- The adapter accepts both `reset_fixture` (contract) and `reset_fixtures`
  (`app/db.py`).

### Person 2 (still needed)

See `docs/handoff-p2.md`. In short: `handle_turn` in `app/agent/orchestrator.py`,
writing through Person 1's write tools (including `action=` on refunds and
`log_decision` every turn), using Person 1's schema, never opening
`scenarios/sealed/`. Optional decision fields `llm_fallback` and
`extraction_error` improve automatic cause suggestions.

## 10. Results

Not yet available. This section will hold the dev and sealed results for both
modes, the confusion matrices, per-tag accuracy, failure examples, label-error
fixes and the baseline comparison, copied from `eval/reports/` after the runs.

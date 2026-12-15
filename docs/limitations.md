# Known limitations

- **Small sealed set.** 60 scenarios: one scenario is about 1.7 percentage
  points, and a 95% interval around 80% runs from roughly 68% to 88%. Small
  differences between runs or modes are noise; the paired McNemar test in
  `eval/reports/<set>_comparison.md` says whether a gap is meaningful.
- **Synthetic data.** Customers, orders and conversations are generated or
  written by the team. Real customer language is messier (typos, mixed
  languages, several requests in one message).
- **English only.**
- **Labels from one person's reading of the policy.** Scenarios are labelled
  by hand by Person 3; a misreading becomes a label error. Fixes are logged in
  `docs/evaluation.md` and never applied silently to the sealed set.
- **A small policy.** 14 rules plus kickoff changes. Real returns policies
  have far more exceptions.
- **Contract ambiguities decided by us.** Day counting, the R7 per-order
  limit, and R9 after a partial refund are decided in `policy/POLICY.md`
  section 10; another reading would change some labels.
- **Order-level partial refunds.** An R10 fee is stored against the order's
  highest-priced item via `issue_order_refund`. Scoring uses `refunds.action`,
  so a fee that equals that item's price is still PARTIAL_REFUND. Person 2
  must pass `action="PARTIAL_REFUND"`; if they omit it, the column defaults
  to `REFUND` and the scenario is scored wrong.
- **Scoring needs the audit log.** ASK / DENY / INFO outcomes leave no action
  row and are read from the logged decision; if the agent fails to log a
  decision, the scenario is scored as `NO_ACTION`.
- **LLM free tiers.** Rate limits restrict throughput; the committed LLM cache
  (`LLM_OFFLINE=1`) makes the evaluation re-runnable without keys.

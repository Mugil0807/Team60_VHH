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
- **Synthetic data assumptions (Person 1).** The distributions in the generated
  store (order counts, prices, delivery times, refund rates) are guessed, not
  fitted to real data, and there is no seasonality except the festival rule.
  Results on this store say little about real traffic patterns.
- **Eval cleanup cannot undo a wrong address change on non-fixture orders.**
  Cleanup restores fixture rows to their known state, but an address wrongly
  changed on a generated order has no saved original to restore.
- **Partitioning is designed, not built.** The plan for 50M orders is in
  `docs/data-model.md` section 6; the repo has one unpartitioned `orders` table.
- **Late fees are stored against one item.** An R10 late fee is order-level but
  is recorded on the order's highest-priced item, so per-item refund totals
  include a fee that belongs to the whole order.
- **LLM free tiers.** Rate limits restrict throughput; the committed LLM cache
  (`LLM_OFFLINE=1`) makes the evaluation re-runnable without keys.

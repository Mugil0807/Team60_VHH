# Evaluation and error analysis

| Interpreter | Development | Sealed | Sealed provider errors | Cases paid above the label, sealed |
|---|---:|---:|---:|---:|
| Keyword baseline | 114/120 (95%) | 15/60 (25%) | 0 | 0 |
| NVIDIA Nemotron 3.5 Lightning | 108/120 (90%) | 49/60 (81.7%) | 3 | 0 |

All scores require the exact final action, amount and escalation flag plus matching database effects. The evaluator inspects actual refund deltas, replacement records, address changes and escalation counts. It runs each conversation in an isolated transaction and rolls it back. The saved triples independently scored 49/60 with the offline scorer.

The hosted model improved by 34 correct sealed conversations over the baseline. The simpler interpreter had an advantage on the development set's literal command phrasing. The small synthetic corpus repeats a limited number of policy families and does not establish real-world performance.

## Development and freeze

The original Bolt endpoint reported a degraded function. Its NVIDIA-hosted alternative Lightning passed a live smoke test. The first Lightning development run scored 92/120 with 14 provider or validation failures. After adding examples for short returns and address changes and enforcing a structured output schema, the final development run reached 108/120 with zero provider errors. The final interpreter was frozen in ac6d8eb before its sealed run. Initial results are archived in results/initial.

On the final development run, six expected replacements became clarifications. Six more cases had a frozen festival-label error. Their November 30 delivery predates the December 1 start of the extension. Sealed errors comprised three expected denials turned into clarifications, two expected replacements turned into clarifications, three unavailable or invalid model responses, and three more festival-label errors. Original labels, failures and predictions are retained.

## Policy and database evidence

The old policy paid six electronics refunds that the shortened window in version 2 denies. Using the same revised development labels, the keyword baseline scored 108/120 under v1 and 114/120 under v2. A separate test demonstrates an eligible festival extension across both policy versions. Multi-turn scenarios cover customers changing their minds.

The actual execution plans on 200,000 orders show a parallel scan becoming an index scan for the item lookup. Twelve automated tests passed using a clean Python environment, the archived source and a real PostgreSQL database. A DOM-driven test of the UI exercised the live HTTP app and NVIDIA endpoint. An eligible return issued 79900 paise with five tool events; the repeat issued zero with four events. A headless graphical browser failed to launch in the sandbox, so visual layout was not independently verified. Docker Compose and public hosting were not run here.

[Sealed predictions](../results/nvidia-sealed-v2.csv) · [Sealed database comparisons](../results/nvidia-sealed-v2.json) · [Development results](../results/nvidia-dev-v2.json) · [Query plans](query-plans.txt) · [Runbook](runbook.md)

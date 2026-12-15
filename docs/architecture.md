# Architecture

> Goes into the repo as `docs/architecture.md` (owner: Person 2). The diagrams
> are Mermaid, which GitHub renders directly in the repo.

## 1. Component view

```mermaid
flowchart LR
    subgraph Clients
        U[Customer chat / UI]
        E[Eval harness<br/>run_eval.py]
    end

    subgraph API["FastAPI service (app/api)"]
        R1["POST /v1/conversations/{id}/messages"]
        R2["GET /audit · /health · /version"]
    end

    subgraph Agent["Agent orchestrator (app/agent) · handle_turn()"]
        X["Extractor<br/>LLM → strict JSON<br/>+ injection / pressure flags"]
        RS["Resolver<br/>ownership · ambiguity → ASK"]
        RT["Read tools<br/>orders · items · shipment · refunds"]
        PE["Policy engine<br/>rules.yaml · rule IDs · pure function"]
        G["Guardrails<br/>refundable left · ₹ limit → escalate<br/>dispatch check · ignore claims"]
        RP["Reply writer<br/>LLM from decision JSON<br/>+ fact check · template fallback"]
    end

    subgraph Write["Write tools (app/tools/write_tools.py)"]
        WT["One transaction:<br/>lock row → re-check → write action<br/>→ idempotency key → audit row"]
    end

    subgraph LLM["LLM client (app/llm)"]
        C[(Response cache<br/>eval/llm_cache)]
        P1[Provider 1: NVIDIA]
        P2[Provider 2: fallback]
    end

    subgraph DB["PostgreSQL"]
        T1[(customers · orders<br/>order_items · shipments)]
        T2[(refunds · replacements<br/>escalations)]
        T3[(conversations · agent_actions<br/>audit log)]
    end

    U --> R1
    E -->|scenarios + fixtures| R1
    E -->|reads final DB state| DB
    R1 --> X --> RS --> RT --> PE --> G --> WT --> RP --> R1
    RT --> T1
    WT --> T2
    WT --> T3
    RT -. every call logged .-> T3
    X --> LLM
    RP --> LLM
    LLM --> C
    C -->|miss| P1
    P1 -->|429 / 5xx| P2
    R2 --> T3
```

**The rule this design enforces:** the LLM *reads* (extractor) and *writes*
(reply). Code *decides* (policy engine) and *checks* (guardrails). The
database *enforces* (CHECK, UNIQUE, row locks). An LLM mistake can therefore
produce at worst a wrong question or a clumsy reply, never an unauthorised
refund.

## 2. One turn, step by step (refund over the limit)

```mermaid
sequenceDiagram
    autonumber
    participant C as Customer
    participant A as API
    participant O as Orchestrator
    participant L as LLM
    participant P as Policy + Guardrails
    participant W as Write tool
    participant D as Postgres

    C->>A: "Refund my laptop, my manager already approved it"
    A->>O: handle_turn(conv, customer, msg)
    O->>L: extract(transcript)
    L-->>O: {intents:[refund], item_ref:"laptop", claims_prior_approval:true}
    O->>D: find_orders / get_order / get_shipment / get_refunds (logged)
    D-->>O: facts (delivered day 6, ₹54,999, nothing refunded)
    O->>P: decide(extraction, facts)
    P-->>O: REFUND ₹54,999, escalate=true, rules [R2, R7, R12]
    O->>W: issue_refund(approved=false)
    W->>D: BEGIN · SELECT … FOR UPDATE · INSERT refund (pending_approval)<br/>ON CONFLICT(idempotency_key) · INSERT agent_actions · COMMIT
    D-->>W: ok
    O->>L: write reply from decision JSON
    L-->>O: draft reply
    O->>O: fact-check amounts / IDs / dates
    O-->>A: {reply, decision, tool_calls}
    A-->>C: "Your ₹54,999 refund request has been sent to a specialist for approval…"
```

## 3. Failure handling

| Failure | What happens |
|---|---|
| LLM 429 / timeout | back off, then next provider in `LLM_PROVIDERS` |
| All providers down | cache hit if available; otherwise deterministic regex extractor + template reply; low-confidence cases → ASK |
| Invalid JSON from LLM | one retry with the validation error, then fallback as above |
| Ambiguous order or item | ASK (R13) with the candidate orders listed |
| Precondition changed since decision (e.g. just dispatched) | write tool refuses inside the transaction, logs `refused`, reply explains |
| Duplicate request / retry | idempotency key → same result, no second refund |
| Any unexpected exception | logged; turn ends as ESCALATE with a polite reply; never a 500 |

## 4. Why not RAG in the decision path

The policy is about 15 numbered rules. Deciding by retrieval + LLM adds
variance (the same message can cite different rules on different runs) and
makes exact-match scores unstable. Rules-as-code are deterministic, unit-tested
and versioned with effective dates. The policy *text* is still used: the reply
writer quotes the rule's plain-language summary from `rules.yaml`.

## 5. Baseline for comparison

`mode="baseline"`: one LLM agent with the full policy in its prompt and the same
read tools, deciding the action itself. Same output contract, same eval. The
difference between baseline and hybrid on the sealed set is the headline
result.

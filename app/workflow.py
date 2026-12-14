import uuid
from psycopg.types.json import Jsonb
from app.interpret import interpret
from app.policy import Decision, decide


class MissingSession(Exception):
    pass


class RequestConflict(Exception):
    pass


def resolve(db, session, request_id, message, backend, version=2):
    # Caller owns the transaction. Serialise turns so follow-ups see the latest case.
    state = db.execute(
        "SELECT customer_id,pending FROM sessions WHERE token=%s FOR UPDATE", (session,)
    ).fetchone()
    if not state:
        raise MissingSession()
    existing = db.execute(
        "SELECT message,receipt FROM cases WHERE session_id=%s AND request_id=%s",
        (session, request_id),
    ).fetchone()
    if existing:
        if existing["message"] != message:
            raise RequestConflict()
        return existing["receipt"]
    intent = interpret(message, state["pending"], backend)
    calls = []

    def log(tool, **result):
        calls.append({"tool": tool, "result": result})

    customer = state["customer_id"]
    sql = """SELECT id,reference FROM orders WHERE customer_id=%s"""
    args = [customer]
    if intent.reference:
        sql += " AND reference=%s"
        args.append(intent.reference)
    orders = db.execute(sql + " ORDER BY placed DESC,id DESC LIMIT 10", args).fetchall()
    log("find_orders", references=[o["reference"] for o in orders])
    rows = []
    if orders:
        rows = db.execute(
            """SELECT i.id,i.name,i.qty,i.paid,i.category,o.reference,o.id AS order_id,
            c.tier,c.region FROM order_items i JOIN orders o ON i.order_id=o.id
            JOIN customers c ON c.id=o.customer_id WHERE o.customer_id=%s AND o.id=ANY(%s)
            ORDER BY i.id FOR UPDATE OF i""",
            (customer, [o["id"] for o in orders]),
        ).fetchall()
        if intent.item and intent.intent in ("refund", "replace"):
            rows = [r for r in rows if intent.item.casefold() in r["name"].casefold()]
        log("get_order_items", matches=len(rows))
        if len(orders) == 1 and intent.intent in ("track", "address"):
            rows = rows[:1]
    row = None
    if len(rows) != 1:
        choices = ", ".join(
            dict.fromkeys(f"{r['reference']} ({r['name']})" for r in rows[:5])
        )
        decision = Decision(
            "clarify", "R1", "Which order and item do you mean? " + choices
        )
    else:
        row = rows[0]
        shipment = db.execute(
            "SELECT state,promised,delivered FROM shipments WHERE order_id=%s FOR UPDATE",
            (row["order_id"],),
        ).fetchone()
        row.update(shipment or dict(state=None, promised=None, delivered=None))
        log("get_shipment_status", state=row["state"])
        prior = db.execute(
            "SELECT id,units FROM refunds WHERE item_id=%s", (row["id"],)
        ).fetchone()
        replaced = db.execute(
            "SELECT id FROM replacements WHERE item_id=%s", (row["id"],)
        ).fetchone()
        log("get_remedy_history", refunded=bool(prior), replaced=bool(replaced))
        decision = decide(intent, row, prior, replaced, version)
    action = decision.action
    case_id = uuid.uuid4()
    if action in ("refund", "partial_refund"):
        record = db.execute(
            "INSERT INTO refunds(item_id,amount,units) VALUES (%s,%s,%s) RETURNING id",
            (row["id"], decision.amount, intent.units or row["qty"]),
        ).fetchone()
        log(
            "issue_refund", reference=f"RF-{record['id']}", amount_paise=decision.amount
        )
    elif action == "replacement":
        db.execute("INSERT INTO replacements(item_id) VALUES (%s)", (row["id"],))
        log("create_replacement", item=row["id"])
    elif action == "update_address":
        db.execute(
            "UPDATE shipments SET address=%s WHERE order_id=%s AND state='pending'",
            (intent.address, row["order_id"]),
        )
        log("update_address", order=row["reference"])
    elif action == "escalate":
        log("escalate", status="open")
    receipt = dict(
        case_id=str(case_id),
        action=action,
        amount_paise=decision.amount,
        escalated=action == "escalate",
        reply=decision.reason,
        rule=decision.rule,
        policy_version=version,
        backend=backend,
        order_reference=row["reference"] if row else None,
        tool_calls=calls,
    )
    if decision.amount:
        receipt["reply"] += (
            f" ₹{decision.amount / 100:.2f}. Reference {calls[-1]['result']['reference']}."
        )
    db.execute(
        "INSERT INTO cases VALUES (%s,%s,%s,%s,%s)",
        (case_id, session, request_id, message, Jsonb(receipt)),
    )
    if action == "escalate":
        db.execute(
            "INSERT INTO escalations(case_id,reason) VALUES (%s,%s)",
            (case_id, decision.reason),
        )
    for call in calls:
        db.execute(
            "INSERT INTO agent_action_log(case_id,tool,result) VALUES (%s,%s,%s)",
            (case_id, call["tool"], Jsonb(call["result"])),
        )
    db.execute(
        "UPDATE sessions SET pending=%s WHERE token=%s",
        (Jsonb(intent.model_dump()) if action == "clarify" else None, session),
    )
    return receipt

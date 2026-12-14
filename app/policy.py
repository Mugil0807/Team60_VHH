from dataclasses import dataclass
from app.store import TODAY


@dataclass
class Decision:
    action: str
    rule: str
    reason: str
    amount: int = 0


def decide(intent, row, previous, replaced, version):
    if intent.intent == "track":
        return Decision(
            "status",
            "R2",
            f"Order {row['reference']} shipment status: {row['state'] or 'unknown'}.",
        )
    if intent.intent == "unknown":
        return Decision(
            "escalate", "R7", "A support specialist will review this request."
        )
    if intent.intent == "address":
        if row["state"] != "pending":
            return Decision(
                "deny", "R6", "Only shipments awaiting dispatch can change address."
            )
        if not intent.address:
            return Decision("clarify", "R6", "What new delivery address should I use?")
        return Decision(
            "update_address", "R6", "Delivery address updated before dispatch."
        )
    if previous:
        if previous["units"] < row["qty"]:
            return Decision(
                "escalate",
                "R4",
                "A partial refund exists. A specialist must identify the remaining units.",
            )
        return Decision(
            "deny", "R7", f"This item already has refund RF-{previous['id']}."
        )
    if replaced:
        return Decision("deny", "R7", "A replacement already exists for this item.")
    if (
        intent.intent == "replace"
        and row["state"] == "shipped"
        and (TODAY - row["promised"]).days > 3
    ):
        return Decision(
            "replacement", "R2", "Overdue shipment qualifies for a replacement."
        )
    if row["state"] is None or row["state"] == "delivered" and row["delivered"] is None:
        return Decision("escalate", "R7", "Delivery evidence is incomplete.")
    if row["state"] != "delivered" or row["category"] == "perishable":
        return Decision(
            "deny", "R3", "The item is ineligible under the delivery or category rule."
        )
    window = 14 if row["category"] == "apparel" else (7 if version == 2 else 10)
    window += 7 if row["tier"] == "gold" else 0
    window += 3 if row["region"] == "remote" else 0
    if (
        version == 2
        and row["category"] == "apparel"
        and "2026-12-01" <= row["delivered"].isoformat() <= "2026-12-10"
    ):
        window += 5
    age = (TODAY - row["delivered"]).days
    if age < 0:
        return Decision("escalate", "R7", "Recorded delivery date needs review.")
    if age > window:
        return Decision("deny", "R3", f"The {window}-day return window has closed.")
    if intent.intent == "replace":
        return (
            Decision("replacement", "R2", "Damaged item qualifies for replacement.")
            if intent.damage_reported
            else Decision("clarify", "R2", "Was the delivered item damaged?")
        )
    units = intent.units or row["qty"]
    if units > row["qty"]:
        return Decision(
            "clarify",
            "R4",
            f"There are {row['qty']} units. How many are you returning?",
        )
    amount = row["paid"] * units // row["qty"]
    if amount > 500000:
        return Decision(
            "escalate", "R5", "The eligible amount requires human approval."
        )
    if amount == 0:
        return Decision("deny", "R4", "There is no refundable balance.")
    return Decision(
        "refund" if units == row["qty"] else "partial_refund",
        "R4",
        "Refund issued.",
        amount,
    )

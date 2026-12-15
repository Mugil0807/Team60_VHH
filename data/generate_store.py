"""Seeded generator for the synthetic store (owner: Person 1).

    python -m data.generate_store --seed 42            (inside the container)

Writes five CSV files to data/out/ (git-ignored): customers, orders, order_items,
shipments, refunds. data/load_store.py then bulk-loads them with COPY.

Design rules
  * One numpy Generator, seeded from --seed. Every random draw happens in a fixed
    order, so the same seed (and numpy version) gives byte-identical files.
  * All dates are relative to STORE_TODAY (env), never the real clock.
  * Money is whole rupees held as integers while generating (exact, no float
    rounding) and written as "1499.00" for NUMERIC(12,2).
  * Generated IDs are X1000001 and up. IDs whose digits start with 9 are reserved
    for scenario fixtures and are never produced here.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

try:  # .env is optional; real env vars win
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

OUT_DIR = Path(__file__).resolve().parent / "out"
DAY = 86_400  # seconds
ID_BASE = 1_000_001  # first ID number; 7 digits, first digit 1 -> never in the reserved 9xxxxxx range
HISTORY_DAYS = 400  # orders are spread over the last 400 days

# --- distributions (all of these are written up as assumptions in DATA.md) ----------------
TIERS = ["standard", "silver", "gold"]
TIER_P = [0.70, 0.22, 0.08]
REGIONS = ["metro", "tier2", "remote"]
REGION_P = [0.60, 0.30, 0.10]
PROMISE_DAYS = np.array([3, 5, 8])  # days from order to promised_by, per region

CATEGORIES = ["electronics", "apparel", "home", "grocery", "beauty", "books", "gift_card"]
CAT_P = [0.12, 0.28, 0.18, 0.17, 0.12, 0.10, 0.03]
PRICE_BANDS = {  # INR, whole rupees (low, high)
    "electronics": (1_500, 60_000),
    "apparel": (300, 4_000),
    "home": (400, 15_000),
    "grocery": (50, 1_500),
    "beauty": (150, 3_000),
    "books": (200, 900),
}
GIFT_CARD_VALUES = [500, 1_000, 2_000, 5_000]
ITEMS_PER_ORDER_P = [0.57, 0.31, 0.09, 0.03]  # 1..4 items -> mean 1.58
QTY_P = [0.85, 0.10, 0.04, 0.01]  # 1..4 units (electronics and gift cards are always 1)
OPENED_P = {"electronics": 0.45, "apparel": 0.30, "home": 0.25, "grocery": 0.50,
            "beauty": 0.40, "books": 0.15, "gift_card": 0.0}  # only matters once delivered
OUT_OF_STOCK_P = 0.06

# delivery outcome per order
ONTIME, SLIGHT, LATE, LOST, STUCK = range(5)
OUTCOME_P = [0.912, 0.03, 0.04, 0.01, 0.008]  # on time / 1-2 days late / 3-12 days late / lost / never arrived
RETURNED_SHARE = 0.015  # delivered shipments later marked 'returned'
ODD_ADDRESS_SHARE = 0.03

# messy cases built on purpose
BOUNDARY_SHARE = 0.02  # orders whose delivery date lands exactly on a window edge
BOUNDARY_DAYS = [15, 16, 30, 31, 37, 38, 45, 46, 52, 53]  # days before STORE_TODAY (R1 R2 R4 R5 edges +-1)
SERIAL_SHARE = 0.01  # customers with 3+ refunds in the last 90 days (R11)
ORDERS_PER_SERIAL = 5
REFUND_PROB = {"delivered": 0.044, "returned": 0.5, "lost": 0.6}  # per item, for ~6% overall
AUTO_LIMIT = 5_000  # R7, used only to make history look realistic

FIRST = ["Aarav", "Vivaan", "Aditya", "Arjun", "Ishaan", "Rohan", "Karan", "Rahul", "Sanjay", "Vikram",
         "Ananya", "Diya", "Isha", "Kavya", "Meera", "Neha", "Priya", "Riya", "Sneha", "Tanvi"]
LAST = ["Sharma", "Verma", "Iyer", "Nair", "Reddy", "Patel", "Singh", "Gupta", "Mehta", "Das",
        "Khan", "Joshi", "Menon", "Bose", "Kapoor", "Rao", "Pillai", "Shah", "Chopra", "Banerjee"]
PRODUCTS = {
    "electronics": ["Wireless Headphones", "Bluetooth Speaker", "Smartwatch", "Power Bank", "Laptop Stand",
                    "Mechanical Keyboard", "Gaming Mouse", "Tablet", "Action Camera", "Smart Bulb Kit"],
    "apparel": ["Cotton T-Shirt", "Denim Jeans", "Running Shoes", "Hoodie", "Formal Shirt",
                "Kurta Set", "Winter Jacket", "Sports Shorts", "Saree", "Sneakers"],
    "home": ["Mixer Grinder", "Bedsheet Set", "Air Fryer", "Table Lamp", "Cookware Set",
             "Curtains", "Vacuum Cleaner", "Storage Bins", "Wall Clock", "Water Purifier"],
    "grocery": ["Basmati Rice 5kg", "Cold Pressed Oil", "Assorted Nuts", "Green Tea", "Protein Bars",
                "Masala Spice Box", "Organic Honey", "Filter Coffee", "Muesli", "Olive Oil"],
    "beauty": ["Face Serum", "Sunscreen SPF50", "Shampoo", "Lipstick", "Perfume",
               "Moisturiser", "Hair Oil", "Face Wash", "Beard Trimmer", "Nail Kit"],
    "books": ["Thriller Novel", "Cookbook", "Self-Help Paperback", "Children's Storybook", "History Hardcover",
              "Python Handbook", "Poetry Collection", "Biography", "Travel Guide", "Comic Omnibus"],
    "gift_card": ["Store Gift Card"] * 10,
}
SKU_PREFIX = {"electronics": "ELE", "apparel": "APP", "home": "HOM", "grocery": "GRO",
              "beauty": "BEA", "books": "BOK", "gift_card": "GFT"}
STREETS = ["MG Road", "Station Road", "Gandhi Nagar", "Nehru Street", "Park Avenue", "Temple Lane",
           "Lake View Road", "Market Street", "Civil Lines", "Residency Road"]
CITIES = [  # indexed by region: metro, tier2, remote
    ["Mumbai", "Delhi", "Bengaluru", "Chennai", "Hyderabad", "Kolkata", "Pune"],
    ["Jaipur", "Lucknow", "Indore", "Nagpur", "Coimbatore", "Surat", "Kochi"],
    ["Leh", "Port Blair", "Itanagar", "Kohima", "Aizawl", "Gangtok", "Imphal"],
]
EARLY_STATUS = {  # shipment status for orders 0/1/2 days old (age -> [(status, probability)])
    0: [("created", 0.60), ("packed", 0.40)],
    1: [("created", 0.30), ("packed", 0.50), ("dispatched", 0.20)],
    2: [("created", 0.25), ("packed", 0.35), ("dispatched", 0.25), ("in_transit", 0.15)],
}


def store_today() -> date:
    return date.fromisoformat(os.environ.get("STORE_TODAY", "2026-12-16"))


def pick(table: list[tuple[str, float]], u: float) -> str:
    """Turn one uniform random number into a category using cumulative probabilities."""
    acc = 0.0
    for name, p in table:
        acc += p
        if u < acc:
            return name
    return table[-1][0]


def iso(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat(sep=" ")


def money(rupees: int) -> str:
    return f"{int(rupees)}.00"


# ---------------------------------------------------------------------------------------
# customers
# ---------------------------------------------------------------------------------------
def gen_customers(rng, n: int, today_ts: int) -> dict:
    tier = rng.choice(3, size=n, p=TIER_P)
    region = rng.choice(3, size=n, p=REGION_P)
    first = rng.integers(0, len(FIRST), n)
    last = rng.integers(0, len(LAST), n)
    # joined 401..1200 days ago, so always before the oldest order (399 days ago)
    created = today_ts - rng.integers(401, 1200, n) * DAY + rng.integers(0, DAY, n)
    nums = ID_BASE + np.arange(n)
    return {
        "id": [f"C{x}" for x in nums],
        "name": [f"{FIRST[f]} {LAST[ln]}" for f, ln in zip(first, last)],
        # the id number in the email makes it unique (the table has UNIQUE(email))
        "email": [f"{FIRST[f]}.{LAST[ln]}.{x}@example.com".lower() for f, ln, x in zip(first, last, nums)],
        "tier": tier, "region": region, "created": created,
    }


# ---------------------------------------------------------------------------------------
# orders (order level only; items and shipments hang off these arrays)
# ---------------------------------------------------------------------------------------
def gen_orders(rng, cust: dict, n_orders: int, today_ts: int) -> dict:
    n_c = len(cust["id"])
    cust_idx = rng.integers(0, n_c, n_orders)
    boundary = rng.random(n_orders) < BOUNDARY_SHARE
    boundary_t = rng.choice(BOUNDARY_DAYS, n_orders)
    outcome = rng.choice(5, size=n_orders, p=OUTCOME_P)
    outcome[boundary] = ONTIME  # boundary orders must be delivered, on time
    age = rng.integers(0, HISTORY_DAYS, n_orders)  # whole days between order and STORE_TODAY

    # Serial refunders: take ~1% of customers and give each 5 recent, normally delivered orders.
    # (Without this, a random customer has about one order in any 90-day window.)
    n_serial = round(SERIAL_SHARE * n_c)
    serial = rng.choice(n_c, n_serial, replace=False)
    candidates = np.flatnonzero((outcome == ONTIME) & ~boundary & (age >= 10) & (age <= 85))
    chosen = rng.choice(candidates, n_serial * ORDERS_PER_SERIAL, replace=False)
    cust_idx[chosen] = np.repeat(serial, ORDERS_PER_SERIAL)
    is_serial = np.zeros(n_c, dtype=bool)
    is_serial[serial] = True

    # days from order to delivery (dd), by outcome. The customer's region decides the promise.
    promise = PROMISE_DAYS[cust["region"][cust_idx]]
    ontime_d = np.maximum(2, promise - rng.integers(0, 3, n_orders))
    slight_d = promise + rng.integers(1, 3, n_orders)  # 1-2 days after promised_by: NOT late enough for R10
    late_d = promise + rng.integers(3, 13, n_orders)  # 3-12 days after promised_by: R10 partial refund
    dd = np.select([outcome == ONTIME, outcome == SLIGHT, outcome == LATE], [ontime_d, slight_d, late_d], 10**6)

    # Boundary orders: choose the order date so delivery lands exactly boundary_t days before today.
    age = np.where(boundary, boundary_t + dd, age)
    age = np.where(outcome == LOST, rng.integers(8, HISTORY_DAYS, n_orders), age)
    age = np.where(outcome == STUCK, rng.integers(promise + 8, HISTORY_DAYS, n_orders), age)  # 7+ days past promise

    order_ts = today_ts - age * DAY + rng.integers(8 * 3600, 20 * 3600, n_orders)  # placed 08:00-20:00

    # Sort by time so IDs increase with time, like a real store.
    perm = np.argsort(order_ts, kind="stable")
    o = {"cust": cust_idx, "outcome": outcome, "age": age, "dd": dd, "promise": promise,
         "ts": order_ts, "boundary": boundary}
    o = {k: v[perm] for k, v in o.items()}
    o["is_serial"] = is_serial
    o["id"] = [f"O{ID_BASE + i}" for i in range(n_orders)]
    return o


# ---------------------------------------------------------------------------------------
# shipments (one per order)
# ---------------------------------------------------------------------------------------
def gen_shipments(rng, o: dict, cust: dict, today: date, today_ts: int) -> dict:
    n = len(o["id"])
    end_of_today = today_ts + 23 * 3600 + 59 * 60
    u_stat, u_flow, u_disp, u_deliv, u_ret = (rng.random(n) for _ in range(5))
    house = rng.integers(1, 400, n)
    street = rng.integers(0, len(STREETS), n)
    city = rng.integers(0, 7, n)
    pin = rng.integers(100_000, 900_000, n)
    odd = rng.random(n)
    region = cust["region"][o["cust"]]

    status, disp, deliv, promised, address = [], [], [], [], []
    for i in range(n):
        a, oc, dd = int(o["age"][i]), int(o["outcome"][i]), int(o["dd"][i])
        if oc == LOST:
            st = "lost"
        elif oc == STUCK:
            st = "in_transit"  # never delivered, not (yet) marked lost
        elif a < 3:
            st = pick(EARLY_STATUS[a], u_stat[i])  # brand-new orders: mostly created/packed
        elif a >= dd:
            st = "returned" if u_ret[i] < RETURNED_SHARE else "delivered"
        else:
            st = "dispatched" if u_flow[i] < 0.2 else "in_transit"  # still on its way (some already late)
        status.append(st)

        day_start = today_ts - a * DAY
        # dispatched 2-14h after the order was placed (keeps dispatch before delivery, which is >= day 2)
        disp.append(None if st in ("created", "packed")
                    else min(int(o["ts"][i]) + int((2 + 12 * u_disp[i]) * 3600), end_of_today))
        deliv.append(day_start + dd * DAY + 8 * 3600 + int(u_deliv[i] * 12 * 3600)
                     if st in ("delivered", "returned") else None)
        promised.append(date.fromordinal(today.toordinal() - a + int(o["promise"][i])).isoformat())

        base = f"{house[i]}, {STREETS[street[i]]}, {CITIES[region[i]][city[i]]} {pin[i]}"
        if odd[i] < ODD_ADDRESS_SHARE:  # a few awkwardly formatted addresses on purpose
            v = int(odd[i] / ODD_ADDRESS_SHARE * 4)
            base = [base.upper(),
                    base.replace(", ", "  "),
                    f"{house[i]} {STREETS[street[i]]} {CITIES[region[i]][city[i]]}",  # no pin code
                    f"Flat {house[i] % 20 + 1}B, {base}  "][v]
        address.append(base)
    return {"id": [f"S{ID_BASE + i}" for i in range(n)], "status": status, "disp": disp,
            "deliv": deliv, "promised": promised, "address": address}


# ---------------------------------------------------------------------------------------
# order items
# ---------------------------------------------------------------------------------------
def gen_items(rng, o: dict, s: dict) -> dict:
    n_orders = len(o["id"])
    n_items = rng.choice([1, 2, 3, 4], n_orders, p=ITEMS_PER_ORDER_P)
    order_of = np.repeat(np.arange(n_orders), n_items)  # item -> index of its order
    n = len(order_of)
    cat = rng.choice(len(CATEGORIES), n, p=CAT_P)
    u_price = rng.random(n)
    price = np.zeros(n, dtype=np.int64)
    name_idx = rng.integers(0, 10, n)
    for ci, cname in enumerate(CATEGORIES):
        m = cat == ci
        if cname == "gift_card":
            price[m] = rng.choice(GIFT_CARD_VALUES, int(m.sum()))
        else:
            lo, hi = PRICE_BANDS[cname]
            # log-uniform: cheaper goods are more common than expensive ones inside a band
            price[m] = np.clip(np.exp(math.log(lo) + u_price[m] * (math.log(hi) - math.log(lo))).round(), lo, hi)
    qty = rng.choice([1, 2, 3, 4], n, p=QTY_P)
    qty[(cat == CATEGORIES.index("electronics")) | (cat == CATEGORIES.index("gift_card"))] = 1

    delivered = np.array([st in ("delivered", "returned") for st in s["status"]])[order_of]
    opened = delivered & (rng.random(n) < np.array([OPENED_P[c] for c in CATEGORIES])[cat])
    in_stock = rng.random(n) >= OUT_OF_STOCK_P
    return {
        "id": [f"I{ID_BASE + i}" for i in range(n)],
        "order": order_of, "cat": cat, "price": price, "qty": qty, "opened": opened, "in_stock": in_stock,
        "sku": [f"{SKU_PREFIX[CATEGORIES[c]]}-{k:03d}" for c, k in zip(cat, name_idx)],
        "name": [PRODUCTS[CATEGORIES[c]][k] for c, k in zip(cat, name_idx)],
    }


# ---------------------------------------------------------------------------------------
# historical refunds
# ---------------------------------------------------------------------------------------
def gen_refunds(rng, today_ts: int, o: dict, s: dict, it: dict) -> tuple[list[tuple], np.ndarray]:
    n_i = len(it["id"])
    total = it["price"] * it["qty"]  # what was paid for the item, whole rupees
    item_status = np.array(s["status"], dtype=object)[it["order"]]
    eligible = np.isin(item_status, ["delivered", "returned", "lost"])  # refunds happen after delivery/loss
    used = np.zeros(n_i, dtype=bool)
    refunded = np.zeros(n_i, dtype=np.int64)  # sum of ISSUED refunds, feeds order_items.refunded_amount
    rows: list[tuple] = []  # (item_idx, amount, status, rule_ids, reason, created_ts, action)
    hi = today_ts + 23 * 3600

    def add(i: int, lo: int, uniform_time: bool, force_issued: bool) -> None:
        t, st = int(total[i]), item_status[i]
        r = rng.random(6)
        full = st in ("returned", "lost") or r[0] < 0.6
        amount = t if full else min(t - 1, max(1, int(t * (0.1 + 0.6 * r[1]))))
        if force_issued:
            status = "issued"
        elif amount > AUTO_LIMIT:  # big refunds often waited for a human
            status = "pending_approval" if r[2] < 0.35 else ("issued" if r[2] < 0.95 else "rejected")
        else:
            status = "issued" if r[2] < 0.95 else "rejected"
        # when: spread evenly (serial refunders) or soon after delivery (most people ask within ~a week)
        ts = lo + int(r[3] * (hi - lo)) if uniform_time else lo + min(hi - lo, int(-math.log(1 - r[3]) * 7 * DAY))
        if st == "lost":
            rules, reason = ["R10"], "Shipment lost in transit"
        elif st == "returned":
            rules, reason = ["R1"], "Returned item refunded"
        elif not full:
            rules, reason = (["R10"], "Late delivery compensation") if r[4] < 0.5 else (["R6"], "Partial refund for minor damage")
        else:
            rules, reason = (["R1"], "Changed mind within return window") if r[4] < 0.6 else (["R6"], "Item damaged on arrival")
        rows.append((i, amount, status, rules, reason, ts, "REFUND" if full else "PARTIAL_REFUND"))
        used[i] = True
        if status == "issued":
            refunded[i] += amount
            if not full and r[5] < 0.12:  # a second partial refund on the same item (never beyond what was paid)
                r2 = rng.random(2)
                amt2 = max(1, int((t - amount) * (0.2 + 0.6 * r2[0])))
                rows.append((i, amt2, "issued", ["R6"], "Additional partial refund",
                             min(hi, ts + int(r2[1] * 14 * DAY)), "PARTIAL_REFUND"))
                refunded[i] += amt2

    def window_start(i: int) -> int:
        oi = it["order"][i]
        return int(o["ts"][oi]) + 5 * DAY if item_status[i] == "lost" else int(s["deliv"][oi])

    # 1) serial refunders: 3-5 issued refunds each, all inside the last 90 days
    cust_of_item = o["cust"][it["order"]]
    recent = eligible & (o["age"][it["order"]] <= 85) & o["is_serial"][cust_of_item]
    by_customer: dict[int, list[int]] = {}
    for i in np.flatnonzero(recent):
        by_customer.setdefault(int(cust_of_item[i]), []).append(int(i))
    for c in sorted(by_customer):
        items = by_customer[c]
        k = int(rng.integers(3, 6))
        for i in [items[j] for j in rng.permutation(len(items))[:k]]:
            add(i, max(window_start(i), today_ts - 89 * DAY), uniform_time=True, force_issued=True)

    # 2) everyone else: each eligible item has a status-dependent chance of a refund
    u = rng.random(n_i)
    for i in np.flatnonzero(eligible & ~used):
        if u[i] < REFUND_PROB[item_status[i]]:
            add(int(i), window_start(int(i)), uniform_time=False, force_issued=False)

    rows.sort(key=lambda r: r[5])  # chronological, so refund_id increases with time
    return rows, refunded


# ---------------------------------------------------------------------------------------
# write CSVs + sanity checks
# ---------------------------------------------------------------------------------------
def write_csv(path: Path, header: list[str], rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)  # None is written as empty, which COPY ... CSV reads as NULL


def generate(seed: int, n_customers: int, n_orders: int, out: Path) -> dict:
    today = store_today()
    today_ts = int(datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp())
    rng = np.random.default_rng(seed)

    cust = gen_customers(rng, n_customers, today_ts)
    o = gen_orders(rng, cust, n_orders, today_ts)
    s = gen_shipments(rng, o, cust, today, today_ts)
    it = gen_items(rng, o, s)
    refund_rows, refunded = gen_refunds(rng, today_ts, o, s, it)

    total = it["price"] * it["qty"]
    order_total = np.bincount(it["order"], weights=total, minlength=n_orders).round().astype(np.int64)
    assert (refunded <= total).all(), "a refund exceeds what was paid"

    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "customers.csv", ["customer_id", "name", "email", "tier", "region", "created_at"],
              ((cust["id"][i], cust["name"][i], cust["email"][i], TIERS[cust["tier"][i]],
                REGIONS[cust["region"][i]], iso(cust["created"][i])) for i in range(n_customers)))
    write_csv(out / "orders.csv", ["order_id", "customer_id", "created_at", "total_paid"],
              ((o["id"][i], cust["id"][o["cust"][i]], iso(o["ts"][i]), money(order_total[i]))
               for i in range(n_orders)))
    write_csv(out / "order_items.csv",
              ["order_item_id", "order_id", "sku", "name", "category", "unit_price", "qty",
               "is_opened", "in_stock", "refunded_amount"],
              ((it["id"][i], o["id"][it["order"][i]], it["sku"][i], it["name"][i], CATEGORIES[it["cat"][i]],
                money(it["price"][i]), it["qty"][i], "t" if it["opened"][i] else "f",
                "t" if it["in_stock"][i] else "f", money(refunded[i])) for i in range(len(it["id"]))))
    write_csv(out / "shipments.csv",
              ["shipment_id", "order_id", "status", "address", "promised_by", "dispatched_at", "delivered_at"],
              ((s["id"][i], o["id"][i], s["status"][i], s["address"][i], s["promised"][i],
                iso(s["disp"][i]) if s["disp"][i] is not None else None,
                iso(s["deliv"][i]) if s["deliv"][i] is not None else None) for i in range(n_orders)))
    write_csv(out / "refunds.csv",
              ["order_item_id", "amount", "status", "rule_ids", "reason", "action", "conversation_id",
               "idempotency_key", "created_at"],
              ((it["id"][i], money(amt), st, "{" + ",".join(rules) + "}", reason, action, None,
                f"hist-{n:07d}", iso(ts))
               for n, (i, amt, st, rules, reason, ts, action) in enumerate(refund_rows, 1)))

    # ---- sanity checks: nothing in the reserved range --------------------------------
    for ids in (cust["id"], o["id"], it["id"], s["id"]):
        assert not any(x[1] == "9" for x in ids), "generated an ID in the reserved 9xxxxxx range"

    # ---- summary (these numbers go into DATA.md) ------------------------------------
    cutoff = today_ts - 90 * DAY
    per_cust: Counter = Counter()
    for i, _, st, _, _, ts, _ in refund_rows:
        if ts >= cutoff and st != "rejected":
            per_cust[int(o["cust"][it["order"][i]])] += 1
    # calendar days between the delivery DATE and STORE_TODAY (delivery is at 08-20h, so floor to the day first)
    deliv_days = Counter((today_ts - int(d) // DAY * DAY) // DAY for d, b in zip(s["deliv"], o["boundary"]) if b and d)
    return {
        "customers": n_customers, "orders": n_orders, "items": len(it["id"]),
        "items_per_order": round(len(it["id"]) / n_orders, 2),
        "refund_rows": len(refund_rows),
        "items_with_refund_pct": round(100 * len({r[0] for r in refund_rows}) / len(it["id"]), 2),
        "shipment_status": dict(Counter(s["status"])),
        "customers_3plus_refunds_90d_pct": round(100 * sum(1 for v in per_cust.values() if v >= 3) / n_customers, 2),
        "boundary_delivery_days_ago": dict(sorted(deliv_days.items())),
        "items_fully_refunded": int(((refunded == total) & (refunded > 0)).sum()),
        "items_partly_refunded": int(((refunded < total) & (refunded > 0)).sum()),
        "out_of_stock_items": int((~it["in_stock"]).sum()),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--customers", type=int, default=50_000)
    ap.add_argument("--orders", type=int, default=200_000)
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    args = ap.parse_args()
    summary = generate(args.seed, args.customers, args.orders, args.out)
    print(f"STORE_TODAY={store_today()} seed={args.seed} -> {args.out}")
    for k, v in summary.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()

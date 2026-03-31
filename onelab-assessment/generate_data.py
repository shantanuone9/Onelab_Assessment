"""
Synthetic test-data generator for payments reconciliation.
Produces transactions.csv and settlements.csv with four planted gaps.
"""

import csv, random, uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, ROUND_HALF_DOWN

random.seed(99)

MONTH_START = date(2024, 3, 1)
MONTH_END   = date(2024, 3, 31)
CURRENCIES  = ["USD"] * 8 + ["EUR", "GBP"]
STATUSES    = ["succeeded"] * 9 + ["failed"]

def uid(prefix):
    return prefix + uuid.uuid4().hex[:10].upper()

def rand_date(a, b):
    return a + timedelta(days=random.randint(0, (b - a).days))

def rand_amount(lo=20, hi=3000):
    return Decimal(str(round(random.uniform(lo, hi), 2)))

def settle_date(txn_date):
    """T+1 or T+2, never crosses into next month for normal rows."""
    for offset in [1, 2]:
        d = txn_date + timedelta(days=offset)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        if d.month == txn_date.month:
            return d
    return txn_date  # same day fallback for late-month txns


def generate(n_normal=46,
             txn_path="transactions.csv",
             stl_path="settlements.csv"):
    txns, stls = [], []
    planted = {}

    # ── normal pairs ──────────────────────────────────────────────────────
    for _ in range(n_normal):
        ref   = uid("REF-")
        tdate = rand_date(MONTH_START, MONTH_END)
        amt   = rand_amount()
        cur   = random.choice(CURRENCIES)
        status = random.choice(STATUSES)

        txns.append({
            "transaction_id": uid("TXN-"),
            "customer_id":    uid("CUST-"),
            "amount":         str(amt),
            "currency":       cur,
            "timestamp":      datetime.combine(tdate, datetime.min.time()).isoformat() + "Z",
            "status":         status,
            "reference_id":   ref,
        })
        # Only settle succeeded transactions
        if status == "succeeded":
            sd = settle_date(tdate)
            stls.append({
                "settlement_id":   uid("STL-"),
                "bank_reference":  uid("UTR-"),
                "amount":          str(amt),
                "settlement_date": sd.isoformat(),
                "batch_id":        "BATCH-" + sd.strftime("%Y%m%d"),
                "reference_id":    ref,
            })

    # ── GAP 1 — timing: settlement in next month (April) ─────────────────
    ref1   = uid("REF-")
    amt1   = rand_amount(100, 800)
    tdate1 = rand_date(date(2024, 3, 28), date(2024, 3, 31))
    april  = rand_date(date(2024, 4, 1), date(2024, 4, 3))
    txns.append({
        "transaction_id": uid("TXN-"),
        "customer_id":    uid("CUST-"),
        "amount":         str(amt1),
        "currency":       "USD",
        "timestamp":      datetime.combine(tdate1, datetime.min.time()).isoformat() + "Z",
        "status":         "succeeded",
        "reference_id":   ref1,
    })
    stls.append({
        "settlement_id":   uid("STL-"),
        "bank_reference":  uid("UTR-"),
        "amount":          str(amt1),
        "settlement_date": april.isoformat(),       # <-- APRIL
        "batch_id":        "BATCH-" + april.strftime("%Y%m%d"),
        "reference_id":    ref1,
    })
    planted["timing_gap"] = {"ref": ref1, "txn_date": str(tdate1), "settle_date": str(april)}

    # ── GAP 2 — rounding: $0.01 diff visible only at sum level ───────────
    ref2   = uid("REF-")
    base2  = Decimal(str(round(random.uniform(100, 600), 2))) + Decimal("0.005")
    amt2_p = base2.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)    # platform rounds up
    amt2_s = base2.quantize(Decimal("0.01"), rounding=ROUND_HALF_DOWN)  # bank rounds down
    tdate2 = rand_date(MONTH_START, MONTH_END)
    sd2    = settle_date(tdate2)
    txns.append({
        "transaction_id": uid("TXN-"),
        "customer_id":    uid("CUST-"),
        "amount":         str(amt2_p),
        "currency":       "USD",
        "timestamp":      datetime.combine(tdate2, datetime.min.time()).isoformat() + "Z",
        "status":         "succeeded",
        "reference_id":   ref2,
    })
    stls.append({
        "settlement_id":   uid("STL-"),
        "bank_reference":  uid("UTR-"),
        "amount":          str(amt2_s),             # <-- $0.01 less
        "settlement_date": sd2.isoformat(),
        "batch_id":        "BATCH-" + sd2.strftime("%Y%m%d"),
        "reference_id":    ref2,
    })
    planted["rounding_gap"] = {"ref": ref2, "txn_amount": str(amt2_p), "stl_amount": str(amt2_s)}

    # ── GAP 3 — duplicate settlement (same data, new settlement_id) ───────
    # Pick a random existing settlement to duplicate
    base_stl = random.choice([s for s in stls if Decimal(s["amount"]) > 0])
    stls.append({
        "settlement_id":   uid("STL-"),             # new ID
        "bank_reference":  base_stl["bank_reference"],  # same ref
        "amount":          base_stl["amount"],
        "settlement_date": base_stl["settlement_date"],
        "batch_id":        base_stl["batch_id"],
        "reference_id":    base_stl["reference_id"],
    })
    planted["duplicate_settlement"] = {
        "reference_id": base_stl["reference_id"],
        "original_stl": base_stl["settlement_id"],
    }

    # ── GAP 4 — refund with no matching transaction ────────────────────────
    ghost_ref = uid("REF-")
    amt4      = rand_amount(30, 400)
    rdate     = rand_date(date(2024, 3, 5), date(2024, 3, 25))
    stls.append({
        "settlement_id":   uid("STL-"),
        "bank_reference":  uid("UTR-"),
        "amount":          str(-amt4),              # <-- negative
        "settlement_date": rdate.isoformat(),
        "batch_id":        "BATCH-" + rdate.strftime("%Y%m%d"),
        "reference_id":    ghost_ref,               # not in transactions.csv
    })
    planted["orphan_refund"] = {"reference_id": ghost_ref, "amount": str(-amt4)}

    # Shuffle
    random.shuffle(txns)
    random.shuffle(stls)

    # Write CSVs
    txn_fields = ["transaction_id","customer_id","amount","currency","timestamp","status","reference_id"]
    stl_fields = ["settlement_id","bank_reference","amount","settlement_date","batch_id","reference_id"]

    with open(txn_path, "w", newline="") as f:
        csv.DictWriter(f, fieldnames=txn_fields).writeheader()
        csv.DictWriter(f, fieldnames=txn_fields).writerows(txns)

    with open(stl_path, "w", newline="") as f:
        csv.DictWriter(f, fieldnames=stl_fields).writeheader()
        csv.DictWriter(f, fieldnames=stl_fields).writerows(stls)

    return txns, stls, planted


if __name__ == "__main__":
    txns, stls, planted = generate()
    print(f"Generated {len(txns)} transactions, {len(stls)} settlements")
    print("\nPlanted gaps:")
    for k, v in planted.items():
        print(f"  [{k}] {v}")
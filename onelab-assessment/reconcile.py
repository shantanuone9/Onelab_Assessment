"""
Payments Reconciliation Engine
================================
Matches platform transactions against bank settlements, detects gaps,
and writes a structured gap report.

Usage:
    python recon_engine.py \
        --platform  platform_transactions.csv \
        --settlements bank_settlements.csv \
        --output    gap_report.csv \
        --month     2024-03          # only reconcile this calendar month
        [--tolerance 0.02]           # rounding tolerance per batch (default $0.02)
        [--date-window 2]            # fuzzy date window in days (default 2)
"""

import argparse
import csv
import sys
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from pathlib import Path
from datetime import date, timedelta
from typing import Optional

import pandas as pd
import numpy as np

# ── constants ────────────────────────────────────────────────────────────────

SEVERITY = {
    "unmatched_transaction":  "HIGH",
    "unmatched_settlement":   "HIGH",
    "duplicate_transaction":  "HIGH",
    "timing_gap":             "MEDIUM",
    "ambiguous_match":        "MEDIUM",
    "rounding_mismatch":      "LOW",
}

# ── helpers ──────────────────────────────────────────────────────────────────

def load_platform(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str)
    df.columns = df.columns.str.strip()
    df["txn_date"]    = pd.to_datetime(df["created_at"]).dt.date
    df["gross_dec"]   = df["gross_amount"].apply(safe_decimal)
    df["net_dec"]     = df["net_amount"].apply(safe_decimal)
    df["_matched"]    = False
    df["_match_id"]   = pd.NA          # will hold the settlement_id it matched
    return df


def load_settlements(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str)
    df.columns = df.columns.str.strip()
    df["settle_date"] = pd.to_datetime(df["settlement_date"]).dt.date
    df["gross_dec"]   = df["gross_amount"].apply(safe_decimal)
    df["net_dec"]     = df["net_settled_amount"].apply(safe_decimal)
    df["_matched"]    = False
    df["_match_id"]   = pd.NA
    return df


def safe_decimal(v) -> Decimal:
    try:
        return Decimal(str(v).strip())
    except InvalidOperation:
        return Decimal("0")


def date_from_str(s: str) -> date:
    return pd.to_datetime(s).date()


def month_bounds(month_str: str):
    """'2024-03'  →  (date(2024,3,1), date(2024,3,31))"""
    start = date_from_str(month_str + "-01")
    # last day: go to first of next month, back one day
    if start.month == 12:
        end = date(start.year + 1, 1, 1) - timedelta(days=1)
    else:
        end = date(start.year, start.month + 1, 1) - timedelta(days=1)
    return start, end


def gap_record(gap_type: str, **kwargs) -> dict:
    return {
        "gap_type":   gap_type,
        "severity":   SEVERITY.get(gap_type, "UNKNOWN"),
        **kwargs,
    }


# ── PASS 1 — exact reference match ───────────────────────────────────────────

def pass1_reference_match(ptxn: pd.DataFrame, stl: pd.DataFrame) -> list[dict]:
    """
    Join on transaction_id (platform)  ↔  transaction_ids field (settlement).
    The settlement file stores a pipe-separated list; we explode it first.
    """
    notes = []

    # Build a lookup: txn_id → settlement row index
    ref_map: dict[str, int] = {}
    for idx, row in stl.iterrows():
        for tid in str(row["transaction_ids"]).split("|"):
            tid = tid.strip()
            if tid:
                if tid in ref_map:
                    # Two settlements claim the same txn_id — flag immediately
                    notes.append(gap_record(
                        "ambiguous_match",
                        transaction_id=tid,
                        settlement_id_1=stl.at[ref_map[tid], "settlement_id"],
                        settlement_id_2=row["settlement_id"],
                        note="Two settlements reference the same transaction_id",
                    ))
                else:
                    ref_map[tid] = idx

    for p_idx, p_row in ptxn.iterrows():
        tid = p_row["transaction_id"]
        if tid in ref_map:
            s_idx = ref_map[tid]
            ptxn.at[p_idx, "_matched"]  = True
            ptxn.at[p_idx, "_match_id"] = stl.at[s_idx, "settlement_id"]
            stl.at[s_idx, "_matched"]   = True
            stl.at[s_idx, "_match_id"]  = tid

    matched_p = ptxn["_matched"].sum()
    matched_s = stl["_matched"].sum()
    print(f"  Pass 1 (ref match)   : {matched_p} platform / {matched_s} settlement rows matched")
    return notes


# ── PASS 2 — fuzzy amount + date ─────────────────────────────────────────────

def pass_fuzzy(ptxn: pd.DataFrame, stl: pd.DataFrame,
               date_window: int, label: str) -> list[dict]:
    """
    For still-unmatched rows: match on merchant_id + currency + gross_amount,
    within ±date_window days.  Returns ambiguity notes.
    """
    notes = []
    unmatched_p = ptxn[~ptxn["_matched"]].copy()
    unmatched_s = stl[~stl["_matched"]].copy()

    if unmatched_p.empty or unmatched_s.empty:
        print(f"  {label:30s}: nothing left to match")
        return notes

    # Cross-join on merchant + currency + exact gross amount, then filter by date
    merged = unmatched_p.merge(
        unmatched_s,
        on=["merchant_id", "currency"],
        suffixes=("_p", "_s"),
        how="inner",
    )

    # Amount match
    merged = merged[merged["gross_dec_p"] == merged["gross_dec_s"]]

    # Date proximity
    merged["settle_date_dt"] = pd.to_datetime(merged["settle_date"])
    merged["txn_date_dt"]    = pd.to_datetime(merged["txn_date"])
    merged["date_diff"]      = (merged["settle_date_dt"] - merged["txn_date_dt"]).dt.days.abs()
    merged = merged[merged["date_diff"] <= date_window].copy()
    merged.sort_values("date_diff", inplace=True)

    used_p: set = set()
    used_s: set = set()

    for _, m in merged.iterrows():
        p_idx = m.name   # not useful after merge — use IDs
        p_id  = m["transaction_id"]
        s_id  = m["settlement_id"]

        if p_id in used_p or s_id in used_s:
            continue

        # Check for ambiguity: does this platform row match >1 settlement?
        dup_s = merged[(merged["transaction_id"] == p_id) & (~merged["settlement_id"].isin(used_s))]
        if len(dup_s) > 1:
            notes.append(gap_record(
                "ambiguous_match",
                transaction_id=p_id,
                settlement_id_1=dup_s.iloc[0]["settlement_id"],
                settlement_id_2=dup_s.iloc[1]["settlement_id"],
                note=f"{label}: one platform row matched multiple settlements",
            ))

        # Mark matched in original DataFrames
        p_mask = ptxn["transaction_id"] == p_id
        s_mask = stl["settlement_id"] == s_id
        ptxn.loc[p_mask, "_matched"]  = True
        ptxn.loc[p_mask, "_match_id"] = s_id
        stl.loc[s_mask, "_matched"]   = True
        stl.loc[s_mask, "_match_id"]  = p_id

        used_p.add(p_id)
        used_s.add(s_id)

    new_p = ptxn["_matched"].sum()
    new_s = stl["_matched"].sum()
    print(f"  {label:30s}: {len(used_p)} new pairs matched")
    return notes


# ── PASS 3 — timing gap rescue (wide window, cross-month) ────────────────────

def pass3_timing_rescue(ptxn: pd.DataFrame, stl: pd.DataFrame,
                        month_end: date, wide_window: int = 35) -> list[dict]:
    """
    Re-run fuzzy match with a wide date window.  Any pair found here crossed
    a month boundary — flag as timing_gap.
    """
    notes_before_match: list[dict] = []

    unmatched_p = ptxn[~ptxn["_matched"]].copy()
    unmatched_s = stl[~stl["_matched"]].copy()

    if unmatched_p.empty or unmatched_s.empty:
        print(f"  Pass 3 (timing rescue) : nothing left to try")
        return []

    merged = unmatched_p.merge(
        unmatched_s, on=["merchant_id", "currency"],
        suffixes=("_p", "_s"), how="inner",
    )
    merged = merged[merged["gross_dec_p"] == merged["gross_dec_s"]]
    merged["settle_date_dt"] = pd.to_datetime(merged["settle_date"])
    merged["txn_date_dt"]    = pd.to_datetime(merged["txn_date"])
    merged["date_diff"]      = (merged["settle_date_dt"] - merged["txn_date_dt"]).dt.days.abs()
    merged = merged[(merged["date_diff"] > 2) & (merged["date_diff"] <= wide_window)].copy()
    merged.sort_values("date_diff", inplace=True)

    used_p: set = set()
    used_s: set = set()
    count  = 0

    for _, m in merged.iterrows():
        p_id = m["transaction_id"]
        s_id = m["settlement_id"]
        if p_id in used_p or s_id in used_s:
            continue

        p_mask = ptxn["transaction_id"] == p_id
        s_mask = stl["settlement_id"]   == s_id
        ptxn.loc[p_mask, "_matched"]  = True
        ptxn.loc[p_mask, "_match_id"] = s_id
        stl.loc[s_mask,  "_matched"]  = True
        stl.loc[s_mask,  "_match_id"] = p_id

        txn_date_val    = m["txn_date"]
        settle_date_val = m["settle_date"]

        notes_before_match.append(gap_record(
            "timing_gap",
            transaction_id    = p_id,
            settlement_id     = s_id,
            merchant_id       = m["merchant_id"],
            currency          = m["currency"],
            amount            = str(m["gross_dec_p"]),
            txn_date          = str(txn_date_val),
            settlement_date   = str(settle_date_val),
            date_diff_days    = m["date_diff"],
            note              = (
                f"Txn in {txn_date_val}, settled {settle_date_val} "
                f"({int(m['date_diff'])}d later — crosses month boundary)"
            ),
        ))
        used_p.add(p_id)
        used_s.add(s_id)
        count += 1

    print(f"  Pass 3 (timing rescue) : {count} timing-gap pairs found")
    return notes_before_match


# ── Duplicate detection ───────────────────────────────────────────────────────

def detect_duplicates(ptxn: pd.DataFrame) -> list[dict]:
    """
    Group by (merchant_id, order_id, gross_amount).
    Any group with >1 row is a duplicate cluster.
    Secondary: same gateway_transaction_id on multiple rows.
    """
    notes = []

    # Primary: order_id + amount
    grp = ptxn.groupby(["merchant_id", "order_id", "gross_amount"])
    for (merchant, order, amount), group in grp:
        if len(group) > 1:
            ids = group["transaction_id"].tolist()
            notes.append(gap_record(
                "duplicate_transaction",
                merchant_id      = merchant,
                order_id         = order,
                gross_amount     = amount,
                transaction_ids  = " | ".join(ids),
                duplicate_count  = len(ids),
                note             = f"{len(ids)} platform rows share order_id '{order}' and amount {amount}",
            ))

    # Secondary: gateway_transaction_id collision
    gw_grp = ptxn[ptxn["gateway_transaction_id"].notna()].groupby("gateway_transaction_id")
    for gw_ref, group in gw_grp:
        if len(group) > 1:
            ids = group["transaction_id"].tolist()
            # Only flag if not already caught by order_id check
            already = any(
                set(ids) <= set(n.get("transaction_ids", "").split(" | "))
                for n in notes
            )
            if not already:
                notes.append(gap_record(
                    "duplicate_transaction",
                    merchant_id             = group["merchant_id"].iloc[0],
                    gateway_transaction_id  = gw_ref,
                    transaction_ids         = " | ".join(ids),
                    duplicate_count         = len(ids),
                    note                    = f"Same gateway_transaction_id on {len(ids)} rows",
                ))

    print(f"  Duplicate detection    : {len(notes)} duplicate cluster(s) found")
    return notes


# ── Rounding mismatch detection ───────────────────────────────────────────────

def detect_rounding_mismatches(ptxn: pd.DataFrame, stl: pd.DataFrame,
                                tolerance: Decimal) -> list[dict]:
    """
    For matched pairs, aggregate net_amount by (merchant_id, currency, settlement_date).
    Compare platform sum vs settlement sum; flag if |diff| > tolerance.
    """
    notes = []

    # Build matched pairs: platform rows that have a _match_id
    matched_p = ptxn[ptxn["_matched"] & ptxn["_match_id"].notna()].copy()
    if matched_p.empty:
        return notes

    # Attach settlement date to each matched platform row
    stl_lookup = stl.set_index("settlement_id")[["settle_date", "merchant_id", "currency", "net_dec"]]
    matched_p["settle_date"] = matched_p["_match_id"].map(
        stl.set_index("settlement_id")["settle_date"]
    )
    matched_p["stl_net"] = matched_p["_match_id"].map(
        stl.set_index("settlement_id")["net_dec"]
    )

    # Aggregate by merchant + currency + settlement date
    groups = matched_p.groupby(["merchant_id", "currency", "settle_date"])

    for (merchant, currency, s_date), group in groups:
        platform_sum   = sum(group["net_dec"].tolist())
        settlement_sum = sum(group["stl_net"].tolist())
        diff           = abs(platform_sum - settlement_sum)

        if diff > tolerance:
            notes.append(gap_record(
                "rounding_mismatch",
                merchant_id      = merchant,
                currency         = currency,
                settlement_date  = str(s_date),
                platform_sum     = str(platform_sum),
                settlement_sum   = str(settlement_sum),
                difference       = str(platform_sum - settlement_sum),
                txn_count        = len(group),
                transaction_ids  = " | ".join(group["transaction_id"].tolist()),
                note             = (
                    f"Batch net sum differs by {platform_sum - settlement_sum} "
                    f"across {len(group)} transaction(s)"
                ),
            ))

    print(f"  Rounding mismatch      : {len(notes)} batch(es) with sum-level diff > {tolerance}")
    return notes


# ── Unmatched reporters ───────────────────────────────────────────────────────

def report_unmatched_transactions(ptxn: pd.DataFrame) -> list[dict]:
    unmatched = ptxn[~ptxn["_matched"]]
    notes = []
    for _, row in unmatched.iterrows():
        notes.append(gap_record(
            "unmatched_transaction",
            transaction_id = row["transaction_id"],
            merchant_id    = row["merchant_id"],
            currency       = row["currency"],
            gross_amount   = str(row["gross_dec"]),
            txn_date       = str(row["txn_date"]),
            status         = row["status"],
            note           = "Platform transaction with no matching bank settlement",
        ))
    print(f"  Unmatched transactions : {len(notes)}")
    return notes


def report_unmatched_settlements(stl: pd.DataFrame) -> list[dict]:
    unmatched = stl[~stl["_matched"]]
    notes = []
    for _, row in unmatched.iterrows():
        is_refund = safe_decimal(row["gross_amount"]) < 0
        notes.append(gap_record(
            "unmatched_settlement",
            settlement_id       = row["settlement_id"],
            merchant_id         = row["merchant_id"],
            currency            = row["currency"],
            net_settled_amount  = str(row["net_dec"]),
            settlement_date     = str(row["settle_date"]),
            transaction_ids_ref = row["transaction_ids"],
            note                = (
                "Refund settlement with no matching platform transaction"
                if is_refund else
                "Bank settlement with no matching platform transaction"
            ),
        ))
    print(f"  Unmatched settlements  : {len(notes)}")
    return notes


# ── Gap report writer ─────────────────────────────────────────────────────────

def write_gap_report(gaps: list[dict], output_path: str):
    if not gaps:
        print("\nNo gaps found — books balance!")
        return

    # Collect all field names preserving order, gap_type + severity first
    all_keys: list[str] = ["gap_type", "severity"]
    for g in gaps:
        for k in g:
            if k not in all_keys:
                all_keys.append(k)

    with open(output_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=all_keys, extrasaction="ignore")
        writer.writeheader()
        for g in gaps:
            writer.writerow({k: g.get(k, "") for k in all_keys})

    print(f"\nGap report written → {output_path}  ({len(gaps)} findings)")


# ── Summary printer ───────────────────────────────────────────────────────────

def print_summary(gaps: list[dict]):
    from collections import Counter
    counts = Counter(g["gap_type"] for g in gaps)
    high   = sum(1 for g in gaps if g["severity"] == "HIGH")
    medium = sum(1 for g in gaps if g["severity"] == "MEDIUM")
    low    = sum(1 for g in gaps if g["severity"] == "LOW")

    print("\n" + "═" * 55)
    print("  RECONCILIATION SUMMARY")
    print("═" * 55)
    print(f"  Total findings  : {len(gaps)}")
    print(f"  HIGH            : {high}")
    print(f"  MEDIUM          : {medium}")
    print(f"  LOW             : {low}")
    print("─" * 55)
    for gap_type, count in sorted(counts.items()):
        sev = SEVERITY.get(gap_type, "?")
        print(f"  {gap_type:<30} {count:>3}  [{sev}]")
    print("═" * 55)


# ── Main orchestrator ─────────────────────────────────────────────────────────

def reconcile(
    platform_path:    str,
    settlement_path:  str,
    output_path:      str,
    month_str:        str,
    tolerance:        Decimal = Decimal("0.02"),
    date_window:      int     = 2,
):
    month_start, month_end = month_bounds(month_str)
    print(f"\nReconciling {month_str}  ({month_start} → {month_end})")
    print(f"  Date window  : ±{date_window} days  |  Rounding tolerance : {tolerance}\n")

    # ── Load ──
    ptxn = load_platform(platform_path)
    stl  = load_settlements(settlement_path)
    print(f"Loaded {len(ptxn)} platform transactions, {len(stl)} settlements\n")

    # ── Filter to reconciliation month (platform side only) ──
    # Settlements: keep ALL — even April ones, so the timing rescue can find them
    ptxn_month = ptxn[
        (ptxn["txn_date"] >= month_start) & (ptxn["txn_date"] <= month_end)
    ].copy()
    print(f"Platform rows in {month_str}: {len(ptxn_month)}\n")

    all_gaps: list[dict] = []

    # ── Matching passes ──
    print("── Matching passes ──────────────────────────────────")
    all_gaps += pass1_reference_match(ptxn_month, stl)
    all_gaps += pass_fuzzy(ptxn_month, stl, date_window,
                           label="Pass 2 (fuzzy ±2d)     ")
    all_gaps += pass3_timing_rescue(ptxn_month, stl, month_end)

    # ── Gap detections ──
    print("\n── Gap detections ───────────────────────────────────")
    all_gaps += detect_duplicates(ptxn_month)
    all_gaps += detect_rounding_mismatches(ptxn_month, stl, tolerance)
    all_gaps += report_unmatched_transactions(ptxn_month)
    all_gaps += report_unmatched_settlements(stl)

    # ── Output ──
    print_summary(all_gaps)
    write_gap_report(all_gaps, output_path)
    return all_gaps


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Payments reconciliation engine")
    parser.add_argument("--platform",     required=True,  help="Path to platform_transactions.csv")
    parser.add_argument("--settlements",  required=True,  help="Path to bank_settlements.csv")
    parser.add_argument("--output",       required=True,  help="Path for gap_report.csv output")
    parser.add_argument("--month",        default="2024-03", help="Month to reconcile (YYYY-MM)")
    parser.add_argument("--tolerance",    default="0.02", help="Rounding tolerance per batch")
    parser.add_argument("--date-window",  default=2, type=int, help="Fuzzy date window (days)")
    args = parser.parse_args()

    reconcile(
        platform_path   = args.platform,
        settlement_path = args.settlements,
        output_path     = args.output,
        month_str       = args.month,
        tolerance       = Decimal(args.tolerance),
        date_window     = args.date_window,
    )


if __name__ == "__main__":
    main()
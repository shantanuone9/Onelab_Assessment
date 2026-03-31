"""
Reconciliation engine.

Match logic (waterfall):
  Pass 1 — exact reference_id + amount within ±$0.01 + date within ±2d
  Pass 2 — timing rescue: same reference_id + amount, wider ±35d window
  Pass 3 — duplicate detection on settlements
  Pass 4 — rounding-sum analysis per (batch_id, date)

Outputs:
  unmatched_transactions.csv
  unmatched_settlements.csv
  summary_report.txt
"""

from __future__ import annotations
import io
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

import pandas as pd

# ── helpers ──────────────────────────────────────────────────────────────────

AMOUNT_TOL = Decimal("0.01")
DATE_WIN   = 2
WIDE_WIN   = 35


def to_dec(v) -> Decimal:
    try:
        return Decimal(str(v).strip())
    except InvalidOperation:
        return Decimal("0")


def load_transactions(src) -> pd.DataFrame:
    df = pd.read_csv(src, dtype=str)
    df.columns = df.columns.str.strip()
    df["_amount"] = df["amount"].apply(to_dec)
    df["_date"]   = pd.to_datetime(df["timestamp"]).dt.date
    df["_matched"]  = False
    df["_match_ref"] = pd.NA
    return df


def load_settlements(src) -> pd.DataFrame:
    df = pd.read_csv(src, dtype=str)
    df.columns = df.columns.str.strip()
    df["_amount"] = df["amount"].apply(to_dec)
    df["_date"]   = pd.to_datetime(df["settlement_date"]).dt.date
    df["_matched"]  = False
    df["_match_ref"] = pd.NA
    return df


# ── matching passes ──────────────────────────────────────────────────────────

def _amount_close(a: Decimal, b: Decimal, tol=AMOUNT_TOL) -> bool:
    return abs(a - b) <= tol


def pass_match(txn: pd.DataFrame, stl: pd.DataFrame,
               date_window: int, label: str) -> list[dict]:
    """
    Match unmatched rows on reference_id + close amount + date window.
    Mutates _matched/_match_ref in both DataFrames.
    Returns list of gap dicts for ambiguous matches.
    """
    notes = []
    up = txn[~txn["_matched"]].copy()
    us = stl[~stl["_matched"]].copy()
    if up.empty or us.empty:
        return notes

    # Join on reference_id
    merged = up.merge(us, on="reference_id", suffixes=("_t", "_s"))
    if merged.empty:
        return notes

    # Amount tolerance
    merged = merged[merged.apply(
        lambda r: _amount_close(r["_amount_t"], r["_amount_s"]), axis=1
    )].copy()

    # Date window
    merged["_dd"] = merged.apply(
        lambda r: abs((r["_date_t"] - r["_date_s"]).days), axis=1
    )
    merged = merged[merged["_dd"] <= date_window].sort_values("_dd")

    used_t, used_s = set(), set()
    for _, m in merged.iterrows():
        tid = m["transaction_id"]
        sid = m["settlement_id"]
        if tid in used_t or sid in used_s:
            continue
        # Detect if multiple settlements match same txn (ambiguous)
        candidates = merged[(merged["transaction_id"] == tid) &
                             (~merged["settlement_id"].isin(used_s))]
        if len(candidates) > 1:
            notes.append({
                "gap_type":       "ambiguous_match",
                "reference_id":   m["reference_id"],
                "transaction_id": tid,
                "settlement_ids": " | ".join(candidates["settlement_id"].tolist()),
                "note":           f"{label}: one txn matched {len(candidates)} settlements",
            })

        txn.loc[txn["transaction_id"] == tid,  "_matched"]   = True
        txn.loc[txn["transaction_id"] == tid,  "_match_ref"] = sid
        stl.loc[stl["settlement_id"]  == sid,  "_matched"]   = True
        stl.loc[stl["settlement_id"]  == sid,  "_match_ref"] = tid
        used_t.add(tid); used_s.add(sid)

    return notes


def detect_timing_gaps(txn: pd.DataFrame, stl: pd.DataFrame,
                       month_end: date) -> list[dict]:
    """
    Wide-window pass. Pairs found here crossed a month boundary.
    """
    notes_list: list[dict] = []
    up = txn[~txn["_matched"]].copy()
    us = stl[~stl["_matched"]].copy()
    if up.empty or us.empty:
        return notes_list

    merged = up.merge(us, on="reference_id", suffixes=("_t", "_s"))
    if merged.empty:
        return notes_list

    merged = merged[merged.apply(
        lambda r: _amount_close(r["_amount_t"], r["_amount_s"]), axis=1
    )].copy()
    merged["_dd"] = merged.apply(
        lambda r: abs((r["_date_t"] - r["_date_s"]).days), axis=1
    )
    merged = merged[(merged["_dd"] > DATE_WIN) & (merged["_dd"] <= WIDE_WIN)].sort_values("_dd")

    used_t, used_s = set(), set()
    for _, m in merged.iterrows():
        tid = m["transaction_id"]
        sid = m["settlement_id"]
        if tid in used_t or sid in used_s:
            continue
        txn.loc[txn["transaction_id"] == tid, "_matched"]   = True
        txn.loc[txn["transaction_id"] == tid, "_match_ref"] = sid
        stl.loc[stl["settlement_id"]  == sid, "_matched"]   = True
        stl.loc[stl["settlement_id"]  == sid, "_match_ref"] = tid
        notes_list.append({
            "gap_type":       "timing_gap",
            "reference_id":   m["reference_id"],
            "transaction_id": tid,
            "settlement_id":  sid,
            "txn_date":       str(m["_date_t"]),
            "settlement_date": str(m["_date_s"]),
            "amount":         str(m["_amount_t"]),
            "day_diff":       int(m["_dd"]),
            "note":           f"Transaction {m['_date_t']} settled {int(m['_dd'])}d later on {m['_date_s']}",
        })
        used_t.add(tid); used_s.add(sid)

    return notes_list


def detect_duplicates(stl: pd.DataFrame) -> list[dict]:
    """
    Settlements sharing the same reference_id + amount.
    """
    notes = []
    grp = stl.groupby(["reference_id", "amount"])
    for (ref, amt), g in grp:
        if len(g) > 1:
            ids = g["settlement_id"].tolist()
            notes.append({
                "gap_type":       "duplicate_settlement",
                "reference_id":   ref,
                "amount":         amt,
                "settlement_ids": " | ".join(ids),
                "count":          len(ids),
                "note":           f"{len(ids)} settlements share reference_id '{ref}' and amount {amt}",
            })
    return notes


def detect_rounding_mismatches(txn: pd.DataFrame, stl: pd.DataFrame,
                                tol: Decimal = Decimal("0.005")) -> list[dict]:
    """
    For matched pairs, sum platform vs settlement amounts per batch date.
    Flag batches where the total differs beyond tolerance.
    """
    notes = []
    matched_t = txn[txn["_matched"] & txn["_match_ref"].notna()].copy()
    if matched_t.empty:
        return notes

    matched_t["_stl_amount"] = matched_t["_match_ref"].map(
        stl.set_index("settlement_id")["_amount"]
    )
    matched_t["_stl_date"] = matched_t["_match_ref"].map(
        stl.set_index("settlement_id")["_date"]
    )
    matched_t = matched_t.dropna(subset=["_stl_date"])
    if matched_t.empty:
        return notes

    for sdate, g in matched_t.groupby("_stl_date"):
        p_sum = sum(g["_amount"].tolist())
        s_sum = sum(g["_stl_amount"].tolist())
        diff  = p_sum - s_sum
        if abs(diff) > tol:
            notes.append({
                "gap_type":       "rounding_mismatch",
                "settlement_date": str(sdate),
                "txn_count":      len(g),
                "platform_sum":   str(p_sum),
                "settlement_sum": str(s_sum),
                "difference":     str(diff),
                "transaction_ids": " | ".join(g["transaction_id"].tolist()),
                "note":           f"Batch sum differs by {diff} across {len(g)} txn(s) settled {sdate}",
            })
    return notes


def detect_orphan_refunds(stl: pd.DataFrame) -> list[dict]:
    """
    Negative-amount settlements with no matching transaction in the txn file.
    (identified by _matched=False after all passes)
    """
    notes = []
    orphans = stl[(stl["_amount"] < 0) & (~stl["_matched"])]
    for _, row in orphans.iterrows():
        notes.append({
            "gap_type":       "orphan_refund",
            "settlement_id":  row["settlement_id"],
            "reference_id":   row["reference_id"],
            "amount":         str(row["_amount"]),
            "settlement_date": str(row["_date"]),
            "note":           "Refund settlement with no matching transaction",
        })
    return notes


# ── main reconcile function ───────────────────────────────────────────────────

@dataclass
class ReconResult:
    gaps:                  list[dict]
    unmatched_txn:         pd.DataFrame
    unmatched_stl:         pd.DataFrame
    total_txn:             int
    total_stl:             int
    matched_txn:           int
    matched_stl:           int
    timing_gaps:           list[dict]   = field(default_factory=list)
    duplicate_stls:        list[dict]   = field(default_factory=list)
    rounding_mismatches:   list[dict]   = field(default_factory=list)
    orphan_refunds:        list[dict]   = field(default_factory=list)


def reconcile(txn_src, stl_src,
              month_str: str = "2024-03",
              rounding_tol: Decimal = Decimal("0.005")) -> ReconResult:
    from datetime import date as _date
    y, m = int(month_str.split("-")[0]), int(month_str.split("-")[1])
    month_end = _date(y, m+1, 1) - timedelta(days=1) if m < 12 else _date(y, 12, 31)

    txn = load_transactions(txn_src)
    stl = load_settlements(stl_src)

    all_gaps: list[dict] = []

    # Pass 1 — exact window
    all_gaps += pass_match(txn, stl, DATE_WIN, "Pass1")
    # Pass 2 — timing rescue
    timing = detect_timing_gaps(txn, stl, month_end)
    all_gaps += timing
    # Gap-specific detections
    dupes   = detect_duplicates(stl)
    all_gaps += dupes
    rounding = detect_rounding_mismatches(txn, stl, rounding_tol)
    all_gaps += rounding
    orphans  = detect_orphan_refunds(stl)
    all_gaps += orphans

    unmatched_t = txn[~txn["_matched"]].drop(columns=["_amount","_date","_matched","_match_ref"])
    unmatched_s = stl[~stl["_matched"]].drop(columns=["_amount","_date","_matched","_match_ref"])

    return ReconResult(
        gaps               = all_gaps,
        unmatched_txn      = unmatched_t,
        unmatched_stl      = unmatched_s,
        total_txn          = len(txn),
        total_stl          = len(stl),
        matched_txn        = txn["_matched"].sum(),
        matched_stl        = stl["_matched"].sum(),
        timing_gaps        = timing,
        duplicate_stls     = dupes,
        rounding_mismatches= rounding,
        orphan_refunds     = orphans,
    )


# ── report writers ────────────────────────────────────────────────────────────

def write_outputs(result: ReconResult,
                  out_dir: str = "."):
    p = Path(out_dir)
    p.mkdir(parents=True, exist_ok=True)

    if not result.unmatched_txn.empty:
        result.unmatched_txn.to_csv(p / "unmatched_transactions.csv", index=False)
    if not result.unmatched_stl.empty:
        result.unmatched_stl.to_csv(p / "unmatched_settlements.csv", index=False)

    report = build_summary(result)
    (p / "summary_report.txt").write_text(report, encoding="utf-8")
    return report


def build_summary(result: ReconResult) -> str:
    from collections import Counter
    lines = [
        "═" * 60,
        "  RECONCILIATION SUMMARY REPORT",
        "═" * 60,
        f"  Platform transactions : {result.total_txn}",
        f"  Bank settlements      : {result.total_stl}",
        f"  Matched transactions  : {result.matched_txn}",
        f"  Matched settlements   : {result.matched_stl}",
        f"  Unmatched txns        : {len(result.unmatched_txn)}",
        f"  Unmatched settlements : {len(result.unmatched_stl)}",
        "─" * 60,
        "  GAPS FOUND",
        "─" * 60,
    ]
    if not result.gaps:
        lines.append("  ✓ No gaps detected — books balance!")
    else:
        counts = Counter(g["gap_type"] for g in result.gaps)
        severity = {"timing_gap":"MEDIUM","duplicate_settlement":"HIGH",
                    "rounding_mismatch":"LOW","orphan_refund":"HIGH",
                    "ambiguous_match":"MEDIUM"}
        for gtype, cnt in sorted(counts.items()):
            sev = severity.get(gtype, "?")
            lines.append(f"  [{sev:6}] {gtype:<28} {cnt} finding(s)")
        lines.append("")
        for g in result.gaps:
            lines.append(f"  • {g['gap_type'].upper()}")
            lines.append(f"    {g.get('note','')}")
            for k, v in g.items():
                if k not in ("gap_type", "note"):
                    lines.append(f"    {k}: {v}")
            lines.append("")
    lines.append("═" * 60)
    return "\n".join(lines)


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--transactions",  default="transactions.csv")
    ap.add_argument("--settlements",   default="settlements.csv")
    ap.add_argument("--output-dir",    default="output")
    ap.add_argument("--month",         default="2024-03")
    args = ap.parse_args()

    result = reconcile(args.transactions, args.settlements, args.month)
    report = write_outputs(result, args.output_dir)
    print(report)


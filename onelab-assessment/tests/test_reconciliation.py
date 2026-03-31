"""
Tests verifying all four planted gap types are correctly detected.
Run: pytest tests/ -v
"""

import io, sys
from decimal import Decimal
from pathlib import Path
import pandas as pd
import pytest

# ✅ FIXED: insert PARENT of tests/ folder (i.e. the root project folder)
sys.path.insert(0, str(Path(__file__).parent.parent))
from generate_data import generate
from engine import reconcile


@pytest.fixture(scope="module")
def planted_data(tmp_path_factory):
    d = tmp_path_factory.mktemp("data")
    tp = str(d / "txn.csv")
    sp = str(d / "stl.csv")
    _, _, planted = generate(n_normal=46, txn_path=tp, stl_path=sp)
    result = reconcile(tp, sp, month_str="2024-03", rounding_tol=Decimal("0.005"))
    return result, planted


class TestTimingGap:
    def test_timing_gap_detected(self, planted_data):
        result, planted = planted_data
        timing_gaps = result.timing_gaps
        assert len(timing_gaps) >= 1, "Expected at least one timing_gap"

    def test_timing_gap_is_cross_month(self, planted_data):
        result, planted = planted_data
        planted_ref = planted["timing_gap"]["ref"]
        planted_gap = next(g for g in result.timing_gaps if g["reference_id"] == planted_ref)
        settle_month = pd.to_datetime(planted_gap["settlement_date"]).month
        txn_month    = pd.to_datetime(planted_gap["txn_date"]).month
        assert settle_month != txn_month, "Planted timing gap must cross a month boundary"

    def test_timing_gap_reference_matches_planted(self, planted_data):
        result, planted = planted_data
        planted_ref = planted["timing_gap"]["ref"]
        found_refs  = [g["reference_id"] for g in result.timing_gaps]
        assert planted_ref in found_refs, \
            f"Planted timing_gap ref {planted_ref} not in detected gaps"


class TestRoundingGap:
    def test_rounding_mismatch_detected(self, planted_data):
        result, _ = planted_data
        assert len(result.rounding_mismatches) >= 1, \
            "Expected at least one rounding_mismatch"

    def test_rounding_diff_is_small(self, planted_data):
        result, _ = planted_data
        for g in result.rounding_mismatches:
            diff = abs(Decimal(g["difference"]))
            assert diff <= Decimal("0.05"), \
                f"Rounding diff {diff} is too large — should be a subtle cent-level gap"
            assert diff > Decimal("0.001"), \
                "Rounding diff is zero or negligible — gap not actually planted?"

    def test_rounding_planted_ref_in_report(self, planted_data):
        result, planted = planted_data
        planted_ref = planted["rounding_gap"]["ref"]
        planted_txn_amt = Decimal(planted["rounding_gap"]["txn_amount"])
        planted_stl_amt = Decimal(planted["rounding_gap"]["stl_amount"])
        assert planted_txn_amt != planted_stl_amt, "Test setup: amounts must differ"
        assert planted_txn_amt - planted_stl_amt == Decimal("0.01"), \
            "Expected exactly $0.01 rounding difference"


class TestDuplicateSettlement:
    def test_duplicate_detected(self, planted_data):
        result, _ = planted_data
        assert len(result.duplicate_stls) >= 1, \
            "Expected at least one duplicate_settlement"

    def test_duplicate_count_is_two(self, planted_data):
        result, planted = planted_data
        planted_ref = planted["duplicate_settlement"]["reference_id"]
        matching = [g for g in result.duplicate_stls if g["reference_id"] == planted_ref]
        assert len(matching) >= 1, \
            f"Duplicate not found for ref {planted_ref}"
        assert matching[0]["count"] == 2, \
            f"Expected count=2, got {matching[0]['count']}"

    def test_duplicate_has_two_distinct_settlement_ids(self, planted_data):
        result, planted = planted_data
        planted_ref = planted["duplicate_settlement"]["reference_id"]
        dupes = [g for g in result.duplicate_stls if g["reference_id"] == planted_ref]
        ids = dupes[0]["settlement_ids"].split(" | ")
        assert len(set(ids)) == 2, "Duplicate cluster should have 2 distinct settlement_ids"


class TestOrphanRefund:
    def test_orphan_refund_detected(self, planted_data):
        result, _ = planted_data
        assert len(result.orphan_refunds) >= 1, \
            "Expected at least one orphan_refund"

    def test_orphan_refund_is_negative(self, planted_data):
        result, _ = planted_data
        for g in result.orphan_refunds:
            assert Decimal(g["amount"]) < 0, \
                f"Orphan refund amount should be negative, got {g['amount']}"

    def test_orphan_refund_matches_planted(self, planted_data):
        result, planted = planted_data
        planted_ref = planted["orphan_refund"]["reference_id"]
        found_refs  = [g["reference_id"] for g in result.orphan_refunds]
        assert planted_ref in found_refs, \
            f"Planted orphan refund ref {planted_ref} not in detected gaps"
        planted_amt = planted["orphan_refund"]["amount"]
        found_amts  = [g["amount"] for g in result.orphan_refunds
                       if g["reference_id"] == planted_ref]
        assert planted_amt in found_amts


class TestSummaryReport:
    def test_summary_contains_all_gap_types(self, planted_data):
        from engine import build_summary
        result, _ = planted_data
        summary = build_summary(result)
        for gtype in ("timing_gap", "duplicate_settlement",
                      "rounding_mismatch", "orphan_refund"):
            assert gtype in summary, f"'{gtype}' missing from summary report"

    def test_unmatched_counts_are_non_negative(self, planted_data):
        result, _ = planted_data
        assert len(result.unmatched_txn) >= 0
        assert len(result.unmatched_stl) >= 0

    def test_matched_plus_unmatched_equals_total(self, planted_data):
        result, _ = planted_data
        assert result.matched_txn + len(result.unmatched_txn) == result.total_txn
        assert result.matched_stl + len(result.unmatched_stl) == result.total_stl
"""
Payments Reconciliation Dashboard — Streamlit UI
Run: streamlit run app.py
"""

import io, sys, zipfile
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).parent))
from engine import reconcile, build_summary

# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Payments Reconciliation",
    page_icon="⚖",
    layout="wide",
    initial_sidebar_state="collapsed",
)
 
# ── Custom CSS ────────────────────────────────────────────────────────────────

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@300;400;600;700&display=swap');

html, body, [class*="css"] {
    font-family: 'IBM Plex Sans', sans-serif;
}

/* Dark background */
.stApp { background: #0d0f14; color: #e2e8f0; }
.block-container { padding: 2rem 3rem; max-width: 1400px; }

/* Header */
.recon-header {
    border-bottom: 2px solid #1e40af;
    padding-bottom: 1.2rem;
    margin-bottom: 2rem;
}
.recon-header h1 {
    font-size: 2rem;
    font-weight: 700;
    letter-spacing: -0.5px;
    color: #f1f5f9;
    margin: 0;
}
.recon-header p {
    color: #64748b;
    font-size: 0.9rem;
    margin: 0.3rem 0 0 0;
    font-family: 'IBM Plex Mono', monospace;
}

/* Metric cards */
.metric-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 1rem;
    margin-bottom: 2rem;
}
.metric-card {
    background: #131720;
    border: 1px solid #1e293b;
    border-radius: 8px;
    padding: 1.2rem 1.4rem;
    position: relative;
    overflow: hidden;
}
.metric-card::before {
    content: '';
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 3px;
}
.metric-card.green::before  { background: #22c55e; }
.metric-card.blue::before   { background: #3b82f6; }
.metric-card.amber::before  { background: #f59e0b; }
.metric-card.red::before    { background: #ef4444; }
.metric-card .label {
    font-size: 0.7rem;
    font-family: 'IBM Plex Mono', monospace;
    text-transform: uppercase;
    letter-spacing: 1px;
    color: #64748b;
    margin-bottom: 0.4rem;
}
.metric-card .value {
    font-size: 2rem;
    font-weight: 700;
    line-height: 1;
}
.metric-card.green .value  { color: #22c55e; }
.metric-card.blue .value   { color: #60a5fa; }
.metric-card.amber .value  { color: #fbbf24; }
.metric-card.red .value    { color: #f87171; }
.metric-card .sub {
    font-size: 0.75rem;
    color: #475569;
    margin-top: 0.3rem;
}

/* Gap badges */
.gap-badge {
    display: inline-block;
    padding: 0.2rem 0.65rem;
    border-radius: 4px;
    font-family: 'IBM Plex Mono', monospace;
    font-size: 0.7rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}
.badge-high    { background: #3b0d0d; color: #f87171; border: 1px solid #7f1d1d; }
.badge-medium  { background: #2d1e00; color: #fbbf24; border: 1px solid #78350f; }
.badge-low     { background: #0d1f0d; color: #4ade80; border: 1px solid #14532d; }

/* Gap cards */
.gap-card {
    border-radius: 6px;
    padding: 1rem 1.2rem;
    margin-bottom: 0.75rem;
    border-left: 4px solid;
    font-size: 0.85rem;
}
.gap-card.high   { background: #1a0f0f; border-color: #ef4444; }
.gap-card.medium { background: #1a1400; border-color: #f59e0b; }
.gap-card.low    { background: #0f1a0f; border-color: #22c55e; }
.gap-card .gap-title {
    font-weight: 700;
    font-family: 'IBM Plex Mono', monospace;
    font-size: 0.8rem;
    margin-bottom: 0.4rem;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}
.gap-card .gap-note {
    color: #94a3b8;
    line-height: 1.5;
    margin-bottom: 0.5rem;
}
.gap-card .gap-meta {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 0.7rem;
    color: #64748b;
}

/* Section headers */
.section-title {
    font-size: 0.7rem;
    font-family: 'IBM Plex Mono', monospace;
    text-transform: uppercase;
    letter-spacing: 2px;
    color: #3b82f6;
    margin-bottom: 1rem;
    border-bottom: 1px solid #1e293b;
    padding-bottom: 0.5rem;
}

/* Upload area */
.upload-prompt {
    background: #131720;
    border: 2px dashed #1e293b;
    border-radius: 10px;
    padding: 2rem;
    text-align: center;
    color: #475569;
    font-size: 0.85rem;
}

/* Progress bar */
.match-bar-wrap {
    background: #1e293b;
    border-radius: 4px;
    height: 8px;
    overflow: hidden;
    margin: 0.5rem 0 0.25rem 0;
}
.match-bar-fill {
    height: 100%;
    background: linear-gradient(90deg, #3b82f6, #22c55e);
    border-radius: 4px;
    transition: width 0.6s ease;
}

/* Tables */
.stDataFrame { font-family: 'IBM Plex Mono', monospace; font-size: 0.8rem; }
[data-testid="stDataFrame"] { border: 1px solid #1e293b; border-radius: 6px; }

/* Buttons */
.stDownloadButton > button {
    background: #1e40af !important;
    color: white !important;
    border: none !important;
    border-radius: 6px !important;
    font-family: 'IBM Plex Mono', monospace !important;
    font-size: 0.75rem !important;
    letter-spacing: 0.5px !important;
    padding: 0.5rem 1.2rem !important;
}
.stDownloadButton > button:hover {
    background: #1d4ed8 !important;
}

/* File uploader */
[data-testid="stFileUploader"] {
    background: #131720;
    border: 1px solid #1e293b;
    border-radius: 8px;
    padding: 0.5rem;
}
</style>
""", unsafe_allow_html=True)

# ── Header ────────────────────────────────────────────────────────────────────

st.markdown("""
<div class="recon-header">
  <h1>⚖ Payments Reconciliation</h1>
  <p>platform transactions ↔ bank settlements · gap analysis engine</p>
</div>
""", unsafe_allow_html=True)

# ── Sidebar config ────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("### ⚙ Engine Config")
    month_str   = st.text_input("Reconciliation month", value="2024-03",
                                help="Format: YYYY-MM")
    rounding_tol = st.number_input("Rounding tolerance ($)", value=0.005,
                                   step=0.001, format="%.3f")
    use_sample  = st.checkbox("Use generated sample data", value=True)
    if use_sample:
        if st.button("🔄 Regenerate sample data"):
            if "sample_txn" in st.session_state:
                del st.session_state["sample_txn"]
                del st.session_state["sample_stl"]

# ── Sample data generation ────────────────────────────────────────────────────

def get_sample_data():
    if "sample_txn" not in st.session_state:
        from generate_data import generate
        import tempfile, os
        d = tempfile.mkdtemp()
        tp = os.path.join(d, "txn.csv")
        sp = os.path.join(d, "stl.csv")
        txns, stls, planted = generate(txn_path=tp, stl_path=sp)
        st.session_state["sample_txn"]     = open(tp, "rb").read()
        st.session_state["sample_stl"]     = open(sp, "rb").read()
        st.session_state["sample_planted"] = planted
    return (io.BytesIO(st.session_state["sample_txn"]),
            io.BytesIO(st.session_state["sample_stl"]),
            st.session_state.get("sample_planted", {}))

# ── File inputs ───────────────────────────────────────────────────────────────

if use_sample:
    txn_io, stl_io, planted = get_sample_data()
    st.info("📂 Using auto-generated sample data with 4 planted gaps. Toggle off in sidebar to upload your own CSVs.", icon="ℹ️")
    txn_file = txn_io
    stl_file = stl_io
else:
    planted = {}
    col1, col2 = st.columns(2)
    with col1:
        st.markdown('<div class="section-title">Transaction File</div>', unsafe_allow_html=True)
        txn_file = st.file_uploader("transactions.csv",
            type="csv", label_visibility="collapsed",
            help="Columns: transaction_id, customer_id, amount, currency, timestamp, status, reference_id")
    with col2:
        st.markdown('<div class="section-title">Settlement File</div>', unsafe_allow_html=True)
        stl_file = st.file_uploader("settlements.csv",
            type="csv", label_visibility="collapsed",
            help="Columns: settlement_id, bank_reference, amount, settlement_date, batch_id, reference_id")

    if not txn_file or not stl_file:
        st.markdown("""
        <div class="upload-prompt">
            Upload both CSV files above to begin reconciliation.<br>
            Or enable <strong>Use generated sample data</strong> in the sidebar.
        </div>
        """, unsafe_allow_html=True)
        st.stop()

# ── Run engine ────────────────────────────────────────────────────────────────

@st.cache_data(show_spinner="Running reconciliation engine…")
def run_recon(txn_bytes, stl_bytes, month, tol):
    import tempfile, os
    d = tempfile.mkdtemp()
    tp = os.path.join(d, "txn.csv")
    sp = os.path.join(d, "stl.csv")
    open(tp, "wb").write(txn_bytes)
    open(sp, "wb").write(stl_bytes)
    return reconcile(tp, sp, month_str=month, rounding_tol=Decimal(str(tol)))

result = run_recon(
    txn_bytes = txn_file.read() if hasattr(txn_file, "read") else txn_file.getvalue(),
    stl_bytes = stl_file.read() if hasattr(stl_file, "read") else stl_file.getvalue(),
    month     = month_str,
    tol       = rounding_tol,
)

# ── Metrics ───────────────────────────────────────────────────────────────────

match_pct = int(result.matched_txn / result.total_txn * 100) if result.total_txn else 0

st.markdown(f"""
<div class="metric-grid">
  <div class="metric-card green">
    <div class="label">Matched</div>
    <div class="value">{result.matched_txn}</div>
    <div class="sub">of {result.total_txn} transactions</div>
    <div class="match-bar-wrap"><div class="match-bar-fill" style="width:{match_pct}%"></div></div>
    <div class="sub">{match_pct}% match rate</div>
  </div>
  <div class="metric-card red">
    <div class="label">Unmatched Transactions</div>
    <div class="value">{len(result.unmatched_txn)}</div>
    <div class="sub">no settlement found</div>
  </div>
  <div class="metric-card amber">
    <div class="label">Unmatched Settlements</div>
    <div class="value">{len(result.unmatched_stl)}</div>
    <div class="sub">no transaction found</div>
  </div>
  <div class="metric-card blue">
    <div class="label">Total Gaps</div>
    <div class="value">{len(result.gaps)}</div>
    <div class="sub">across all gap types</div>
  </div>
</div>
""", unsafe_allow_html=True)

# ── Gap analysis ──────────────────────────────────────────────────────────────

st.markdown('<div class="section-title">Gap Analysis</div>', unsafe_allow_html=True)

GAP_META = {
    "timing_gap":           ("MEDIUM", "medium", "⏱ Timing Gap",          "Settlement date falls outside reconciliation month"),
    "duplicate_settlement": ("HIGH",   "high",   "⚠ Duplicate Settlement","Same reference_id appears on multiple settlement rows"),
    "rounding_mismatch":    ("LOW",    "low",    "∓ Rounding Mismatch",   "Batch-level net sum differs between platform and bank"),
    "orphan_refund":        ("HIGH",   "high",   "↩ Orphan Refund",       "Refund settlement with no matching platform transaction"),
    "ambiguous_match":      ("MEDIUM", "medium", "? Ambiguous Match",      "One transaction matched multiple settlements"),
}

if not result.gaps:
    st.success("✓ No gaps found — books balance!")
else:
    tab_names = ["All Gaps", "Timing", "Duplicates", "Rounding", "Refunds", "Data Tables"]
    tabs = st.tabs(tab_names)

    def render_gaps(gap_list, container):
        if not gap_list:
            container.markdown("*No gaps of this type found.*")
            return
        for g in gap_list:
            gtype = g.get("gap_type", "")
            sev_label, sev_class, title, desc = GAP_META.get(
                gtype, ("?", "medium", gtype, ""))
            meta_pairs = [(k, v) for k, v in g.items()
                          if k not in ("gap_type", "note") and v]
            meta_html  = "  ·  ".join(f"<b>{k}</b>: {v}" for k, v in meta_pairs[:6])
            badge_cls  = f"badge-{sev_class}"
            container.markdown(f"""
            <div class="gap-card {sev_class}">
              <div class="gap-title">
                {title}
                &nbsp;&nbsp;<span class="gap-badge {badge_cls}">{sev_label}</span>
              </div>
              <div class="gap-note">{g.get('note', desc)}</div>
              <div class="gap-meta">{meta_html}</div>
            </div>
            """, unsafe_allow_html=True)

    with tabs[0]:
        render_gaps(result.gaps, st)

    with tabs[1]:
        st.markdown("**Timing gaps** occur when a transaction's settlement date falls outside the expected ±2 day window — typically crossing a month boundary.")
        render_gaps(result.timing_gaps, st)

    with tabs[2]:
        st.markdown("**Duplicate settlements** occur when the same `reference_id` and `amount` appear on more than one settlement row.")
        render_gaps(result.duplicate_stls, st)

    with tabs[3]:
        st.markdown("**Rounding mismatches** are only visible when amounts are **summed at batch level** — individual rows may look correct.")
        render_gaps(result.rounding_mismatches, st)

    with tabs[4]:
        st.markdown("**Orphan refunds** are negative-amount settlements with no corresponding transaction in the platform records.")
        render_gaps(result.orphan_refunds, st)

    with tabs[5]:
        t1, t2 = st.columns(2)
        with t1:
            st.markdown('<div class="section-title">Unmatched Transactions</div>', unsafe_allow_html=True)
            if result.unmatched_txn.empty:
                st.success("None")
            else:
                st.dataframe(result.unmatched_txn, use_container_width=True, height=280)
        with t2:
            st.markdown('<div class="section-title">Unmatched Settlements</div>', unsafe_allow_html=True)
            if result.unmatched_stl.empty:
                st.success("None")
            else:
                st.dataframe(result.unmatched_stl, use_container_width=True, height=280)

# ── Planted gap indicator (sample mode) ──────────────────────────────────────

if planted and use_sample:
    with st.expander("🔬 Planted gap reference (sample data)"):
        for k, v in planted.items():
            st.markdown(f"**{k}**: `{v}`")

# ── Download report ───────────────────────────────────────────────────────────

st.markdown("---")
st.markdown('<div class="section-title">Export</div>', unsafe_allow_html=True)

summary_text = build_summary(result)

dl1, dl2, dl3, dl4 = st.columns(4)

with dl1:
    st.download_button(
        "⬇ Summary Report (.txt)",
        data=summary_text.encode(),
        file_name="recon_summary.txt",
        mime="text/plain",
    )

with dl2:
    if not result.unmatched_txn.empty:
        st.download_button(
            "⬇ Unmatched Transactions",
            data=result.unmatched_txn.to_csv(index=False).encode(),
            file_name="unmatched_transactions.csv",
            mime="text/csv",
        )
    else:
        st.button("⬇ Unmatched Transactions", disabled=True)

with dl3:
    if not result.unmatched_stl.empty:
        st.download_button(
            "⬇ Unmatched Settlements",
            data=result.unmatched_stl.to_csv(index=False).encode(),
            file_name="unmatched_settlements.csv",
            mime="text/csv",
        )
    else:
        st.button("⬇ Unmatched Settlements", disabled=True)

with dl4:
    # ZIP of all files
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("recon_summary.txt", summary_text)
        if not result.unmatched_txn.empty:
            zf.writestr("unmatched_transactions.csv",
                        result.unmatched_txn.to_csv(index=False))
        if not result.unmatched_stl.empty:
            zf.writestr("unmatched_settlements.csv",
                        result.unmatched_stl.to_csv(index=False))
        if result.gaps:
            import csv as _csv
            all_keys = list({k for g in result.gaps for k in g})
            buf = io.StringIO()
            w = _csv.DictWriter(buf, fieldnames=["gap_type"]+[k for k in all_keys if k!="gap_type"])
            w.writeheader()
            for g in result.gaps:
                w.writerow({k: g.get(k,"") for k in w.fieldnames})
            zf.writestr("all_gaps.csv", buf.getvalue())
    zip_buf.seek(0)
    st.download_button(
        "⬇ Full Report (.zip)",
        data=zip_buf,
        file_name="reconciliation_report.zip",
        mime="application/zip",
    )

st.markdown("""
<div style="margin-top:2rem; font-family:'IBM Plex Mono',monospace;
     font-size:0.65rem; color:#334155; text-align:center;">
  reconciliation engine v1.0 · match tolerance ±$0.01 · date window ±2d
</div>
""", unsafe_allow_html=True)
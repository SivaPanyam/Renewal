"""Enterprise procurement CSS styling for the Renewal Streamlit dashboard."""
from __future__ import annotations

from typing import Any


def get_theme_css() -> str:
    """Return compact, high-contrast enterprise procurement CSS."""
    return """
    <style>
      :root {
        --rw-navy: #0f172a;
        --rw-slate: #475569;
        --rw-muted: #64748b;
        --rw-surface: #ffffff;
        --rw-bg: #f8fafc;
        --rw-border: #e2e8f0;
        --rw-emerald: #059669;
        --rw-emerald-bg: #ecfdf5;
        --rw-amber: #d97706;
        --rw-amber-bg: #fffbeb;
        --rw-crimson: #dc2626;
        --rw-crimson-bg: #fef2f2;
        --rw-navy-bg: #f1f5f9;
      }

      .stApp {
        background-color: var(--rw-bg);
        color: var(--rw-navy);
      }

      .block-container {
        padding-top: 1.1rem;
        padding-bottom: 1.8rem;
        padding-left: 1.8rem;
        padding-right: 1.8rem;
        max-width: 1440px;
      }

      section[data-testid="stSidebar"] {
        background-color: var(--rw-surface);
        border-right: 1px solid var(--rw-border);
      }

      section[data-testid="stSidebar"] .block-container {
        padding-top: 1rem;
        padding-left: 1rem;
        padding-right: 1rem;
      }

      .rw-sim-banner {
        background-color: var(--rw-navy);
        color: #f8fafc;
        padding: 0.48rem 0.9rem;
        border-radius: 6px;
        font-size: 0.80rem;
        font-weight: 600;
        letter-spacing: 0.01em;
        margin-bottom: 0.55rem;
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 0.5rem;
      }

      .rw-brand-strip {
        font-size: 0.74rem;
        font-weight: 700;
        letter-spacing: 0.06em;
        text-transform: uppercase;
        color: var(--rw-slate);
        margin-bottom: 0.2rem;
      }

      .rw-page-header {
        background-color: var(--rw-surface);
        border: 1px solid var(--rw-border);
        border-radius: 8px;
        padding: 0.9rem 1.1rem;
        margin-bottom: 0.85rem;
      }

      .rw-page-title {
        font-size: 1.35rem;
        font-weight: 700;
        color: var(--rw-navy);
        margin: 0;
        line-height: 1.25;
      }

      .rw-page-subtitle {
        font-size: 0.86rem;
        color: var(--rw-slate);
        margin-top: 0.25rem;
        margin-bottom: 0;
      }

      .rw-badge-row {
        display: flex;
        flex-wrap: wrap;
        gap: 0.4rem;
        margin-top: 0.55rem;
      }

      .status-badge {
        display: inline-block;
        padding: 0.16rem 0.52rem;
        border-radius: 4px;
        font-size: 0.75rem;
        font-weight: 600;
        line-height: 1.35;
        border: 1px solid transparent;
        font-variant-numeric: tabular-nums;
      }

      .badge-emerald {
        background-color: var(--rw-emerald-bg);
        color: #065f46;
        border-color: #a7f3d0;
      }

      .badge-amber {
        background-color: var(--rw-amber-bg);
        color: #92400e;
        border-color: #fde68a;
      }

      .badge-crimson {
        background-color: var(--rw-crimson-bg);
        color: #991b1b;
        border-color: #fecaca;
      }

      .badge-navy {
        background-color: var(--rw-navy-bg);
        color: var(--rw-navy);
        border-color: #cbd5e1;
      }

      .badge-slate {
        background-color: #f1f5f9;
        color: var(--rw-slate);
        border-color: var(--rw-border);
      }

      .rw-hero-banner {
        background-color: var(--rw-surface);
        border: 1px solid var(--rw-border);
        border-left: 5px solid var(--rw-navy);
        border-radius: 8px;
        padding: 0.95rem 1.15rem;
        margin-bottom: 0.85rem;
      }

      .rw-hero-emerald { border-left-color: var(--rw-emerald); }
      .rw-hero-amber { border-left-color: var(--rw-amber); }
      .rw-hero-crimson { border-left-color: var(--rw-crimson); }

      .rw-hero-kicker {
        font-size: 0.73rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: var(--rw-slate);
        margin-bottom: 0.2rem;
      }

      .rw-hero-headline {
        font-size: 1.12rem;
        font-weight: 700;
        color: var(--rw-navy);
        margin-bottom: 0.25rem;
      }

      .rw-hero-detail {
        font-size: 0.86rem;
        color: var(--rw-slate);
        margin: 0;
        font-variant-numeric: tabular-nums;
      }

      .rw-metric-card {
        background-color: var(--rw-surface);
        border: 1px solid var(--rw-border);
        border-top: 3px solid var(--rw-slate);
        border-radius: 7px;
        padding: 0.65rem 0.8rem;
        margin-bottom: 0.55rem;
        min-height: 82px;
      }

      .rw-metric-emerald { border-top-color: var(--rw-emerald); }
      .rw-metric-amber { border-top-color: var(--rw-amber); }
      .rw-metric-crimson { border-top-color: var(--rw-crimson); }
      .rw-metric-navy { border-top-color: var(--rw-navy); }
      .rw-metric-slate { border-top-color: var(--rw-slate); }

      .rw-metric-label {
        font-size: 0.72rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.04em;
        color: var(--rw-muted);
        margin-bottom: 0.22rem;
      }

      .rw-metric-value {
        font-size: 1.05rem;
        font-weight: 700;
        color: var(--rw-navy);
        font-variant-numeric: tabular-nums;
        line-height: 1.25;
        word-break: break-word;
      }

      .rw-metric-sub {
        font-size: 0.74rem;
        color: var(--rw-slate);
        margin-top: 0.2rem;
        font-variant-numeric: tabular-nums;
      }

      .mono-id, code {
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace;
        font-size: 0.84em;
      }

      .rw-draft-card {
        background-color: var(--rw-surface);
        border: 1px solid var(--rw-border);
        border-left: 4px solid var(--rw-emerald);
        border-radius: 8px;
        padding: 0.85rem 1rem;
        margin-top: 0.5rem;
        margin-bottom: 0.75rem;
      }

      .rw-draft-muted {
        border-left-color: var(--rw-slate);
      }

      .rw-draft-pre {
        background-color: #f8fafc;
        border: 1px solid var(--rw-border);
        border-radius: 6px;
        padding: 0.65rem 0.8rem;
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
        font-size: 0.82rem;
        color: var(--rw-navy);
        white-space: pre-wrap;
        margin-top: 0.45rem;
        margin-bottom: 0;
      }

      .rw-denied-panel {
        background-color: var(--rw-crimson-bg);
        border: 1px solid #fecaca;
        border-left: 5px solid var(--rw-crimson);
        border-radius: 8px;
        padding: 1rem 1.15rem;
        margin-bottom: 0.85rem;
      }

      .rw-denied-title {
        font-size: 1.05rem;
        font-weight: 700;
        color: #991b1b;
        margin-bottom: 0.35rem;
      }

      .rw-denied-body {
        font-size: 0.86rem;
        color: #7f1d1d;
        margin: 0;
      }

      .rw-diff-table {
        width: 100%;
        border-collapse: collapse;
        background-color: var(--rw-surface);
        border: 1px solid var(--rw-border);
        border-radius: 6px;
        font-size: 0.83rem;
        font-variant-numeric: tabular-nums;
      }

      .rw-diff-table th {
        background-color: #f1f5f9;
        color: var(--rw-navy);
        text-align: left;
        padding: 0.45rem 0.65rem;
        border-bottom: 1px solid var(--rw-border);
        font-size: 0.76rem;
        text-transform: uppercase;
        letter-spacing: 0.04em;
      }

      .rw-diff-table td {
        padding: 0.45rem 0.65rem;
        border-bottom: 1px solid var(--rw-border);
        color: var(--rw-navy);
        vertical-align: top;
      }

      .rw-section-card {
        background-color: var(--rw-surface);
        border: 1px solid var(--rw-border);
        border-radius: 8px;
        padding: 0.85rem 1rem;
        margin-bottom: 0.75rem;
      }

      .svg-frame {
        background-color: var(--rw-surface);
        border: 1px solid var(--rw-border);
        border-radius: 8px;
        padding: 0.75rem;
        margin-bottom: 0.75rem;
        overflow-x: auto;
      }

      .svg-frame img {
        width: 100%;
        height: auto;
        display: block;
      }
    </style>
    """


def inject_styles(st_module: Any) -> None:
    """Inject enterprise procurement CSS into the active Streamlit app."""
    st_module.markdown(get_theme_css(), unsafe_allow_html=True)

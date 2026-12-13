"""Reusable, HTML-escaped UI components and SVG diagrams for the Renewal dashboard."""
from __future__ import annotations

import base64
import html
from typing import Any, Optional

_EMERALD_TOKENS = frozenset(
    {"kept", "closed", "grant", "granted", "pass", "passed", "true", "cleared", "safe", "none"}
)
_AMBER_TOKENS = frozenset(
    {"overdue", "request_hold", "replace", "create", "pause_contact", "late", "paused", "over_limit"}
)
_CRIMSON_TOKENS = frozenset(
    {"expired", "escalate", "cancel", "revoke", "revoked", "denied", "fail", "failed", "conflict", "unauthorized"}
)
_NAVY_TOKENS = frozenset({"open", "keep", "review_price", "authorized", "active"})


def tone_for_value(value: Any, kind: str = "generic") -> str:
    """Map a domain status, boolean, or action value to a semantic UI tone."""
    if value is None:
        return "slate"
    if isinstance(value, bool):
        if kind in ("cleared", "safe", "authorized", "pass"):
            return "emerald" if value else "amber"
        if kind in ("paused", "over_limit", "conflict"):
            return "amber" if value else "emerald"
        return "emerald" if value else "slate"

    norm = str(value).strip().lower()
    if kind == "reminder" and norm == "none":
        return "slate"
    if norm in _EMERALD_TOKENS:
        return "emerald"
    if norm in _AMBER_TOKENS:
        return "amber"
    if norm in _CRIMSON_TOKENS:
        return "crimson"
    if norm in _NAVY_TOKENS:
        return "navy"
    return "slate"


def status_badge_html(label: str, tone: str = "slate") -> str:
    """Return an escaped HTML status badge span for inline rendering."""
    safe_tone = tone if tone in ("emerald", "amber", "crimson", "navy", "slate") else "slate"
    return f'<span class="status-badge badge-{safe_tone}">{html.escape(str(label))}</span>'


def render_page_header(
    st_module: Any,
    *,
    title: str,
    subtitle: Optional[str] = None,
    badges: Optional[list[tuple[str, str]]] = None,
) -> None:
    """Render the mandatory simulation-only banner, branding strip, and page header."""
    st_module.markdown(
        '<div class="rw-sim-banner">'
        '<span>Simulation only — no emails, orders, payments or bookings are executed.</span>'
        '<span class="mono-id">Offline Deterministic Engine · Zero LLM</span>'
        '</div>'
        '<div class="rw-brand-strip">'
        'RENEWAL · Evidence-driven procurement intelligence · Team .Dev | WorkElate Challenge'
        '</div>',
        unsafe_allow_html=True,
    )

    subtitle_html = (
        f'<p class="rw-page-subtitle">{html.escape(subtitle)}</p>' if subtitle else ""
    )
    badges_html = ""
    if badges:
        spans = "".join(status_badge_html(lbl, tone) for lbl, tone in badges)
        badges_html = f'<div class="rw-badge-row">{spans}</div>'

    st_module.markdown(
        f'<div class="rw-page-header">'
        f'<h1 class="rw-page-title">{html.escape(title)}</h1>'
        f'{subtitle_html}'
        f'{badges_html}'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_hero_banner(
    st_module: Any,
    *,
    kicker: str,
    headline: str,
    detail: str,
    tone: str = "navy",
) -> None:
    """Render a high-signal decision summary banner."""
    safe_tone = tone if tone in ("emerald", "amber", "crimson", "navy") else "navy"
    st_module.markdown(
        f'<div class="rw-hero-banner rw-hero-{safe_tone}">'
        f'<div class="rw-hero-kicker">{html.escape(kicker)}</div>'
        f'<div class="rw-hero-headline">{html.escape(headline)}</div>'
        f'<p class="rw-hero-detail">{html.escape(detail)}</p>'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_metric_row(
    st_module: Any,
    metrics: list[dict[str, Any]],
    columns_per_row: int = 4,
) -> None:
    """Render compact enterprise metric cards in responsive rows."""
    if not metrics:
        return
    step = max(1, int(columns_per_row))
    for idx in range(0, len(metrics), step):
        chunk = metrics[idx : idx + step]
        cols = st_module.columns(len(chunk))
        for col, item in zip(cols, chunk):
            tone = str(item.get("tone") or "slate")
            if tone not in ("emerald", "amber", "crimson", "navy", "slate"):
                tone = "slate"
            label = html.escape(str(item.get("label", "")))
            raw_val = item.get("value", "")
            val_html = html.escape(str(raw_val))
            if item.get("mono"):
                val_html = f'<span class="mono-id">{val_html}</span>'
            sub = item.get("sublabel")
            sub_html = f'<div class="rw-metric-sub">{html.escape(str(sub))}</div>' if sub else ""
            col.markdown(
                f'<div class="rw-metric-card rw-metric-{tone}">'
                f'<div class="rw-metric-label">{label}</div>'
                f'<div class="rw-metric-value">{val_html}</div>'
                f'{sub_html}'
                f'</div>',
                unsafe_allow_html=True,
            )


def render_diff_table(
    st_module: Any,
    diff_rows: list[dict[str, Any]],
    empty_message: str = "No field changes.",
) -> None:
    """Render an escaped HTML field-level diff table across the 5 decision groups."""
    if not diff_rows:
        st_module.info(empty_message)
        return

    body_rows: list[str] = []
    for row in diff_rows:
        grp = html.escape(str(row.get("group", "")))
        fld = html.escape(str(row.get("field", "")))
        before_val = html.escape(repr(row.get("before")))
        after_val = html.escape(repr(row.get("after")))
        body_rows.append(
            f"<tr>"
            f'<td><span class="status-badge badge-navy">{grp}</span></td>'
            f'<td><span class="mono-id">{fld}</span></td>'
            f'<td><span class="mono-id">{before_val}</span></td>'
            f'<td><span class="mono-id">{after_val}</span></td>'
            f"</tr>"
        )

    table_html = (
        '<table class="rw-diff-table">'
        "<thead><tr>"
        "<th>Group</th><th>Field</th><th>Before</th><th>After</th>"
        "</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table>"
    )
    st_module.markdown(table_html, unsafe_allow_html=True)


def render_capacity_draft_banner(
    st_module: Any,
    draft: Optional[str],
    action: Optional[str],
    safety_note: str,
) -> None:
    """Render simulated capacity-only supplier draft or suppression notice."""
    if draft is None:
        badge = status_badge_html("SUPPRESSED / NONE", "slate")
        st_module.markdown(
            f'<div class="rw-draft-card rw-draft-muted">'
            f'<div><strong>Supplier Draft (Not Sent)</strong> {badge}</div>'
            f'<p class="rw-hero-detail" style="margin-top:0.35rem;">'
            f'No external supplier draft is emitted when <code>action={html.escape(str(action))}</code>. '
            f'{html.escape(safety_note)}</p>'
            f'</div>',
            unsafe_allow_html=True,
        )
        return

    badge = status_badge_html("CAPACITY-ONLY DRAFT · NOT SENT", "emerald")
    st_module.markdown(
        f'<div class="rw-draft-card">'
        f'<div><strong>Simulated Supplier Draft (Not Sent)</strong> {badge}</div>'
        f'<p class="rw-hero-detail" style="margin-top:0.3rem;">{html.escape(safety_note)}</p>'
        f'<pre class="rw-draft-pre">{html.escape(draft)}</pre>'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_access_denied_panel(
    st_module: Any,
    *,
    question_id: str,
    viewer_label: str,
    at_ist: str,
    explanation: str,
) -> None:
    """Render strict zero-leak access-denied panel with all-null output disclosure."""
    st_module.markdown(
        f'<div class="rw-denied-panel">'
        f'<div class="rw-denied-title">Access Denied — Unauthorized Viewer Scope</div>'
        f'<p class="rw-denied-body">'
        f'<strong>Question:</strong> <span class="mono-id">{html.escape(question_id)}</span> · '
        f'<strong>Timestamp:</strong> <span class="mono-id">{html.escape(at_ist)}</span> · '
        f'<strong>Viewer:</strong> {html.escape(viewer_label)}'
        f'</p>'
        f'<p class="rw-denied-body" style="margin-top:0.45rem;">'
        f'{html.escape(explanation)}'
        f'</p>'
        f'</div>',
        unsafe_allow_html=True,
    )


def build_pipeline_architecture_svg() -> str:
    """Build crisp enterprise SVG diagram of the Renewal deterministic decision pipeline."""
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 270" width="1120" height="270" role="img" aria-label="Renewal deterministic decision pipeline architecture">
  <rect width="1120" height="270" fill="#f8fafc" rx="8"/>
  <text x="24" y="30" font-family="Segoe UI, Arial, sans-serif" font-size="14" font-weight="700" fill="#0f172a">1. Deterministic Decision-Processing Pipeline (solve.py &amp; agent.py)</text>
  <text x="24" y="48" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">Zero LLM, zero network, strict composite (org, [room,] id) isolation &amp; O(log N) temporal bisect slicing</text>

  <rect x="24" y="72" width="155" height="96" rx="6" fill="#ffffff" stroke="#0f172a" stroke-width="1.5"/>
  <text x="36" y="96" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#0f172a">10 JSONL Tables</text>
  <text x="36" y="114" font-family="Consolas, monospace" font-size="10" fill="#475569">+ questions.jsonl</text>
  <text x="36" y="132" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#475569">UTF-8 / BOM aware</text>
  <text x="36" y="148" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#059669">checks.jsonl isolated</text>

  <line x1="179" y1="120" x2="205" y2="120" stroke="#475569" stroke-width="2"/>
  <polygon points="205,115 215,120 205,125" fill="#475569"/>

  <rect x="215" y="72" width="165" height="96" rx="6" fill="#ffffff" stroke="#475569" stroke-width="1.5"/>
  <text x="227" y="96" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#0f172a">_stage_record()</text>
  <text x="227" y="114" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#475569">Schema &amp; type check</text>
  <text x="227" y="132" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#475569">UTC epoch parse_ts_sec</text>
  <text x="227" y="148" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#d97706">--tolerant quarantine</text>

  <line x1="380" y1="120" x2="406" y2="120" stroke="#475569" stroke-width="2"/>
  <polygon points="406,115 416,120 406,125" fill="#475569"/>

  <rect x="416" y="72" width="180" height="96" rx="6" fill="#ffffff" stroke="#0f172a" stroke-width="1.5"/>
  <text x="428" y="96" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#0f172a">prepare() Indexing</text>
  <text x="428" y="114" font-family="Consolas, monospace" font-size="10" fill="#475569">(org, room, id) buckets</text>
  <text x="428" y="132" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#475569">Blocks ZZ cross-org leaks</text>
  <text x="428" y="148" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#475569">Sorted (at_sec, 0, id)</text>

  <line x1="596" y1="120" x2="622" y2="120" stroke="#475569" stroke-width="2"/>
  <polygon points="622,115 632,120 622,125" fill="#475569"/>

  <rect x="632" y="72" width="180" height="96" rx="6" fill="#ffffff" stroke="#059669" stroke-width="1.8"/>
  <text x="644" y="96" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#0f172a">answer() + Access Gate</text>
  <text x="644" y="114" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#475569">Grant check at &lt;= q_at</text>
  <text x="644" y="132" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#dc2626">Denied -&gt; all-null JSON</text>
  <text x="644" y="148" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#059669">O(log N) bisect slices</text>

  <line x1="812" y1="120" x2="838" y2="120" stroke="#475569" stroke-width="2"/>
  <polygon points="838,115 848,120 838,125" fill="#475569"/>

  <rect x="848" y="72" width="248" height="96" rx="6" fill="#0f172a" stroke="#0f172a" stroke-width="1.5"/>
  <text x="862" y="96" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#ffffff">5-Group Output &amp; Safe Draft</text>
  <text x="862" y="115" font-family="Consolas, monospace" font-size="10" fill="#cbd5e1">agreement | price | approval</text>
  <text x="862" y="131" font-family="Consolas, monospace" font-size="10" fill="#cbd5e1">followup  | next</text>
  <text x="862" y="150" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#6ee7b7">HOLD &lt;lot&gt; / draft guard (0 leaks)</text>

  <rect x="24" y="190" width="1072" height="56" rx="6" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>
  <text x="40" y="213" font-family="Segoe UI, Arial, sans-serif" font-size="11" font-weight="700" fill="#0f172a">Temporal &amp; Privacy Invariants:</text>
  <text x="230" y="213" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">1) Future records (at &gt; q_at or effective &gt; q_at) never visible</text>
  <text x="615" y="213" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">2) Quotation access_ends &lt;= q_at excluded</text>
  <text x="40" y="233" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">3) Receipt mail valid only in [task_at, cutoff_sec) from owner-at-send-time or org lead</text>
  <text x="615" y="233" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">4) Round-half-away-from-zero integer BPS (_round_bps)</text>
</svg>"""


def build_incremental_architecture_svg() -> str:
    """Build crisp enterprise SVG diagram of incremental apply_event() mutation flow."""
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 270" width="1120" height="270" role="img" aria-label="Renewal incremental event processing architecture">
  <rect width="1120" height="270" fill="#f8fafc" rx="8"/>
  <text x="24" y="30" font-family="Segoe UI, Arial, sans-serif" font-size="14" font-weight="700" fill="#0f172a">2. Incremental Event Processing &amp; Idempotency (apply_event)</text>
  <text x="24" y="48" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">Two-phase validate-then-commit with bisect.insort() and minimal task/room invalidation (0 disk re-reads)</text>

  <rect x="24" y="74" width="180" height="96" rx="6" fill="#ffffff" stroke="#0f172a" stroke-width="1.5"/>
  <text x="38" y="98" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#0f172a">Live Event Input</text>
  <text x="38" y="116" font-family="Consolas, monospace" font-size="10" fill="#475569">chat | handoffs | mail</text>
  <text x="38" y="132" font-family="Consolas, monospace" font-size="10" fill="#475569">signoffs | access</text>
  <text x="38" y="150" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#475569">Composite dkey lookup</text>

  <line x1="204" y1="122" x2="234" y2="122" stroke="#475569" stroke-width="2"/>
  <polygon points="234,117 244,122 234,127" fill="#475569"/>

  <rect x="244" y="74" width="215" height="96" rx="6" fill="#ffffff" stroke="#d97706" stroke-width="1.6"/>
  <text x="258" y="98" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#0f172a">Dedupe &amp; Stage Check</text>
  <text x="258" y="116" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#059669">Exact match -&gt; duplicate=True</text>
  <text x="258" y="133" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#dc2626">Payload mismatch -&gt; Conflict</text>
  <text x="258" y="150" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#475569">Zero mutation on error</text>

  <line x1="459" y1="122" x2="489" y2="122" stroke="#475569" stroke-width="2"/>
  <polygon points="489,117 499,122 489,127" fill="#475569"/>

  <rect x="499" y="74" width="205" height="96" rx="6" fill="#ffffff" stroke="#059669" stroke-width="1.6"/>
  <text x="513" y="98" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#0f172a">Atomic Index Commit</text>
  <text x="513" y="116" font-family="Consolas, monospace" font-size="10" fill="#475569">ctx.seen / records_by_key</text>
  <text x="513" y="133" font-family="Consolas, monospace" font-size="10" fill="#475569">bisect.insort(bucket, item)</text>
  <text x="513" y="150" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#059669">Sub-millisecond O(log N)</text>

  <line x1="704" y1="122" x2="734" y2="122" stroke="#475569" stroke-width="2"/>
  <polygon points="734,117 744,122 734,127" fill="#475569"/>

  <rect x="744" y="74" width="352" height="96" rx="6" fill="#0f172a" stroke="#0f172a" stroke-width="1.5"/>
  <text x="758" y="98" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="700" fill="#ffffff">Minimal Affected Re-Evaluation</text>
  <text x="758" y="117" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#cbd5e1">Task-scoped (chat/handoff) -&gt; 1 task</text>
  <text x="758" y="134" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#cbd5e1">Room-scoped (signoff/mail/access) -&gt; room tasks</text>
  <text x="758" y="151" font-family="Segoe UI, Arial, sans-serif" font-size="10" fill="#6ee7b7">Exact parity vs full prepare() rebuild</text>

  <rect x="24" y="190" width="1072" height="56" rx="6" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>
  <text x="40" y="213" font-family="Segoe UI, Arial, sans-serif" font-size="11" font-weight="700" fill="#0f172a">Replay &amp; Scale Guarantees:</text>
  <text x="210" y="213" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">Duplicate replay returns 0 affected questions and unchanged table counts (0.004-0.009 ms)</text>
  <text x="40" y="233" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">At 10,000-person rollout scale, incremental updates recompute ~6/1,201 questions instead of rebuilding all 21,293 records</text>
</svg>"""


def render_svg_diagram(
    st_module: Any,
    svg_str: str,
    caption: Optional[str] = None,
) -> None:
    """Render an SVG safely via base64 data URI <img> inside st.markdown."""
    encoded = base64.b64encode(svg_str.encode("utf-8")).decode("ascii")
    alt_text = html.escape(caption or "Renewal architecture diagram")
    st_module.markdown(
        f'<div class="svg-frame">'
        f'<img src="data:image/svg+xml;base64,{encoded}" alt="{alt_text}" />'
        f'</div>',
        unsafe_allow_html=True,
    )
    if caption:
        st_module.caption(caption)

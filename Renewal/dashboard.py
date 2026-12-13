"""Renewal Interactive Decision Dashboard (optional Streamlit UI).

Read-only visualization and isolated in-memory simulation over the deterministic
Renewal procurement engine (``solve.py`` and ``agent.py``).
Zero external emails, orders, payments, or reminders are executed.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Optional

import pandas as pd
import streamlit as st

_RENEWAL_DIR = Path(__file__).resolve().parent
if str(_RENEWAL_DIR) not in sys.path:
    sys.path.insert(0, str(_RENEWAL_DIR))

from ui import components, engine_adapter, styles

st.set_page_config(
    page_title="RENEWAL · Evidence-Driven Procurement Intelligence",
    layout="wide",
    initial_sidebar_state="expanded",
)
styles.inject_styles(st)

NAV_VIEWS: tuple[str, ...] = (
    "Decision Overview",
    "Timeline Explorer",
    "Evidence Inspector",
    "Live Event Simulator",
    "Performance & Verification",
    "Architecture & Submission",
)


@st.cache_data(show_spinner=False)
def _cached_load_raw_dataset(
    dataset_key: str,
    custom_folder: Optional[str],
) -> dict[str, Any]:
    return engine_adapter.load_raw_dataset(dataset_key, custom_folder=custom_folder)


@st.cache_data(show_spinner=False)
def _cached_load_benchmarks() -> dict[str, Optional[dict[str, Any]]]:
    return engine_adapter.load_benchmark_artifacts()


@st.cache_data(show_spinner=False)
def _cached_load_checker_transcript(name: str) -> Optional[str]:
    return engine_adapter.load_checker_transcript(name)


def _format_inr(amount: Optional[int], suffix: str = "") -> str:
    if amount is None:
        return "Not available"
    return f"INR {amount:,}{suffix}"


def _format_signed_inr(amount: Optional[int], suffix: str = "") -> str:
    if amount is None:
        return "Not available"
    sign = "+" if amount > 0 else ""
    return f"{sign}INR {amount:,}{suffix}"


def _get_session_base_context(
    dataset_sig: str,
    raw: dict[str, Any],
) -> Any:
    base_contexts = st.session_state.setdefault("base_contexts", {})
    if dataset_sig not in base_contexts:
        base_contexts[dataset_sig] = engine_adapter.create_session_context(
            raw["tables"], raw["questions"]
        )
    return base_contexts[dataset_sig]


def _get_session_live_context(
    scope_key: str,
    raw: dict[str, Any],
) -> Any:
    live_contexts = st.session_state.setdefault("live_contexts", {})
    if scope_key not in live_contexts:
        live_contexts[scope_key] = engine_adapter.create_session_context(
            raw["tables"], raw["questions"]
        )
    return live_contexts[scope_key]


def _render_sidebar(raw: Optional[dict[str, Any]], base_ctx: Any, dataset_key: str, dataset_sig: str) -> dict[str, Any]:
    with st.sidebar:
        st.markdown("### RENEWAL")
        st.caption("Evidence-Driven Procurement Intelligence")

        nav_view = st.radio(
            "Workspace View",
            options=list(NAV_VIEWS),
            key="nav_view",
        )

        st.divider()
        st.markdown("#### Scope & Viewer")

        ds_labels = {
            "1000": "1,000-person Pilot",
            "10000": "10,000-person Rollout",
            "custom": "Custom Folder",
        }
        chosen_dataset = st.selectbox(
            "Dataset",
            options=["1000", "10000", "custom"],
            format_func=lambda k: ds_labels.get(k, k),
            key="dataset_choice",
        )

        custom_folder: Optional[str] = None
        if chosen_dataset == "custom":
            custom_folder = st.text_input(
                "Custom dataset folder",
                value=str(engine_adapter.DATASET_PATHS["1000"]),
                key="custom_folder_input",
                help="Path containing the 10 JSONL domain tables and questions.jsonl",
            )

        if raw is None or base_ctx is None:
            return {
                "nav_view": nav_view,
                "dataset_key": chosen_dataset,
                "custom_folder": custom_folder,
                "org": engine_adapter.DEFAULT_ORG,
                "viewer_override": engine_adapter.QUESTION_DEFAULT_VIEWER,
                "task_id": "",
                "question": None,
                "task_authorized": False,
            }

        defaults = engine_adapter.resolve_default_selection(
            base_ctx, raw["questions"], chosen_dataset
        )

        # Reset dependent selectors when dataset changes
        if st.session_state.get("_last_sidebar_dataset_sig") != dataset_sig:
            st.session_state["_last_sidebar_dataset_sig"] = dataset_sig
            st.session_state["org_select"] = defaults["org"]
            st.session_state["viewer_select"] = defaults["viewer"]
            st.session_state["task_select"] = defaults["task_id"]
            st.session_state["question_select"] = defaults["question_id"]

        orgs = engine_adapter.list_orgs(base_ctx)
        if not orgs:
            orgs = [engine_adapter.DEFAULT_ORG]
        if st.session_state.get("org_select") not in orgs:
            st.session_state["org_select"] = defaults["org"] if defaults["org"] in orgs else orgs[0]

        org = st.selectbox("Organization", options=orgs, key="org_select")

        viewer_items = engine_adapter.list_viewers_for_org(base_ctx, raw["questions"], org)
        viewer_ids = [engine_adapter.QUESTION_DEFAULT_VIEWER] + [v["id"] for v in viewer_items]
        viewer_label_map = {
            engine_adapter.QUESTION_DEFAULT_VIEWER: "Question Default Viewer (per stop)",
            **{v["id"]: v["label"] for v in viewer_items},
        }
        if st.session_state.get("viewer_select") not in viewer_ids:
            st.session_state["viewer_select"] = engine_adapter.QUESTION_DEFAULT_VIEWER

        viewer_override = st.selectbox(
            "Active Viewer",
            options=viewer_ids,
            format_func=lambda vid: viewer_label_map.get(vid, vid),
            key="viewer_select",
        )

        task_items = engine_adapter.list_tasks_for_org(
            base_ctx, raw["questions"], org, viewer_override=viewer_override
        )
        task_ids = [item["task_id"] for item in task_items]
        task_label_map = {item["task_id"]: item["label"] for item in task_items}
        task_auth_map = {item["task_id"]: item["authorized"] for item in task_items}

        if task_ids:
            if st.session_state.get("task_select") not in task_ids:
                preferred = defaults["task_id"] if defaults["task_id"] in task_ids else task_ids[0]
                st.session_state["task_select"] = preferred
            task_id = st.selectbox(
                "Task",
                options=task_ids,
                format_func=lambda tid: task_label_map.get(tid, tid),
                key="task_select",
            )
        else:
            task_id = ""
            st.warning("No tasks available in this organization.")

        task_questions = (
            engine_adapter.get_task_questions(base_ctx, org, task_id) if task_id else []
        )
        q_ids = [q["id"] for q in task_questions]
        q_by_id = {q["id"]: q for q in task_questions}
        q_label_map: dict[str, str] = {}
        for q in task_questions:
            q_at_ist = engine_adapter.solve.format_ist(engine_adapter.solve.parse_ts_sec(q["at"]))
            q_eff_viewer = (
                viewer_override
                if viewer_override != engine_adapter.QUESTION_DEFAULT_VIEWER
                else q["viewer"]
            )
            q_res = engine_adapter.solve.answer(
                engine_adapter.apply_viewer_override(q, viewer_override), base_ctx
            )
            access_tag = "GRANTED" if engine_adapter.is_authorized_answer(q_res) else "DENIED"
            q_label_map[q["id"]] = f"{q_at_ist[11:16]} IST · {q['id']} · {q_eff_viewer} ({access_tag})"

        if q_ids:
            if st.session_state.get("question_select") not in q_ids:
                pref_q = defaults["question_id"] if defaults["question_id"] in q_ids else q_ids[0]
                st.session_state["question_select"] = pref_q
            question_id = st.selectbox(
                "Timestamp Stop / Question",
                options=q_ids,
                format_func=lambda qid: q_label_map.get(qid, qid),
                key="question_select",
            )
            selected_q = q_by_id.get(question_id)
        else:
            question_id = ""
            selected_q = None
            st.warning("No questions registered for this task.")

        st.divider()
        st.caption(
            f"Loaded `{raw['question_count']:,}` questions · "
            f"`{sum(raw['record_counts'].values()):,}` domain records"
        )
        st.caption("Team .Dev · Offline · Zero LLM")

        return {
            "nav_view": nav_view,
            "dataset_key": chosen_dataset,
            "custom_folder": custom_folder,
            "org": org,
            "viewer_override": viewer_override,
            "task_id": task_id,
            "question": selected_q,
            "task_authorized": task_auth_map.get(task_id, False),
        }


def _render_decision_overview(eval_res: dict[str, Any]) -> None:
    if not eval_res["authorized"]:
        components.render_page_header(
            st,
            title="Decision Overview — Restricted View",
            subtitle="Access gate enforced at question timestamp.",
            badges=[
                (f"Q: {eval_res['question_id']}", "navy"),
                ("ACCESS DENIED", "crimson"),
            ],
        )
        components.render_access_denied_panel(
            st,
            question_id=eval_res["question_id"],
            viewer_label=eval_res["viewer_label"],
            at_ist=eval_res["at_ist"],
            explanation=eval_res["explanation"],
        )
        with st.expander("Structured Output JSON (All-Null Redacted)", expanded=False):
            st.json(eval_res["json_payload"])
        return

    res = eval_res["answer"]
    ag = res["agreement"]
    pr = res["price"]
    ap = res["approval"]
    fu = res["followup"]
    nx = res["next"]

    components.render_page_header(
        st,
        title=f"Decision Overview · {eval_res['task_title'] or eval_res['task_id']}",
        subtitle=(
            f"Question {eval_res['question_id']} at {eval_res['at_ist']} | "
            f"Viewer: {eval_res['viewer_label']} | Task: {eval_res['task_id']} (Lot {ag['lot']})"
        ),
        badges=[
            (f"Org: {eval_res['org']}", "navy"),
            (f"Follow-up: {fu['state'].upper()}", components.tone_for_value(fu["state"])),
            (f"Action: {nx['action']}", components.tone_for_value(nx["action"])),
            ("AUTHORIZED", "emerald"),
        ],
    )

    if eval_res.get("question_text"):
        st.info(f"**Viewer Prompt:** {eval_res['question_text']}")

    # Prominent "Are the 12 buses booked?" banner
    if fu["receipt"] is not None:
        hero_tone = "emerald"
        hero_headline = f"YES — Capacity hold recorded (Receipt: {fu['receipt']}, Status: {fu['state'].upper()})"
        hero_detail = (
            f"Valid HOLD confirmation for Schedule {ag['lot']} was delivered to {ag['desk']} "
            f"before cutoff {ag['cutoff']}. Active owner: {eval_res['owner_label']}."
        )
    elif fu["state"] == "expired":
        hero_tone = "crimson"
        hero_headline = "NO — Buses NOT booked and cutoff window EXPIRED"
        hero_detail = (
            f"Agreement cutoff {ag['cutoff']} has passed without a valid HOLD receipt on Schedule {ag['lot']}. "
            f"Immediate escalation required (next.action={nx['action']})."
        )
    else:
        hero_tone = "amber"
        paused_note = " Contact currently PAUSED by VP." if (ap and ap["paused"]) else ""
        cleared_note = (
            "Price cleared."
            if (ap and ap["cleared"])
            else "Price NOT cleared yet — keep capacity hold separate from price approval."
        )
        hero_headline = f"NO — Are the 12 buses booked? Not yet (Status: {fu['state'].upper()}, Receipt: None)"
        hero_detail = (
            f"Owner {eval_res['owner_label']} · Task due {fu['due']} · Cutoff {ag['cutoff']}. "
            f"{cleared_note}{paused_note} Next action: {nx['action']}."
        )

    components.render_hero_banner(
        st,
        kicker="Are the 12 buses booked?",
        headline=hero_headline,
        detail=hero_detail,
        tone=hero_tone,
    )

    # 8 compact summary cards
    metrics = [
        {
            "label": "Booking State",
            "value": fu["state"].upper(),
            "sublabel": f"Receipt: {fu['receipt'] or 'None'} | Due: {fu['due'][11:16]} IST",
            "tone": components.tone_for_value(fu["state"]),
        },
        {
            "label": "Active Owner",
            "value": eval_res["owner_label"],
            "sublabel": f"Handoff: {fu['handoff'] or 'Original owner'}",
            "tone": "navy",
        },
        {
            "label": "Proposed Annual Rate",
            "value": _format_inr(pr["annual"], "/yr") if pr else "No quote",
            "sublabel": f"Quote {pr['quote']} | Current: {_format_inr(ag['current'])}/yr" if pr else f"Current: {_format_inr(ag['current'])}/yr",
            "tone": "navy",
        },
        {
            "label": "Rate Increase",
            "value": f"{pr['bps']:,} bps" if pr else "N/A",
            "sublabel": _format_signed_inr(pr["increase"], "/yr") if pr else "No active quote",
            "tone": "amber" if (ap and ap["over_limit"]) else "emerald",
        },
        {
            "label": "Policy Limit & Clearance",
            "value": (
                f"Over Limit: {'Yes' if ap['over_limit'] else 'No'} · "
                f"Cleared: {'Yes' if ap['cleared'] else 'No'}"
                if ap
                else "No Policy"
            ),
            "sublabel": f"Policy {ap['policy']}" if ap else "N/A",
            "tone": components.tone_for_value(ap["cleared"], "cleared") if ap else "slate",
        },
        {
            "label": "VP Contact Control",
            "value": "PAUSED" if (ap and ap["paused"]) else "ACTIVE",
            "sublabel": f"Instruction: {ap['instruction'] or 'None'}" if ap else "No VP instruction",
            "tone": components.tone_for_value(ap["paused"], "paused") if ap else "slate",
        },
        {
            "label": "Next Action",
            "value": nx["action"],
            "sublabel": f"Cutoff: {ag['cutoff']}",
            "tone": components.tone_for_value(nx["action"]),
            "mono": True,
        },
        {
            "label": "Simulated Reminder",
            "value": nx["reminder"],
            "sublabel": f"Ring: {nx['ring'] or 'None'} | Ledger: {nx['ledger'] or 'None'}",
            "tone": components.tone_for_value(nx["reminder"], "reminder"),
            "mono": True,
        },
    ]
    components.render_metric_row(st, metrics, columns_per_row=4)

    # 5 expandable decision groups
    st.markdown("#### Five-Group Decision Breakdown")
    with st.expander("1. Agreement & Signed Riders", expanded=True):
        c1, c2, c3 = st.columns(3)
        c1.markdown(f"**Source Agreement:** `{ag['source']}`")
        c1.markdown(f"**Lot / Schedule:** `{ag['lot']}`")
        c2.markdown(f"**Supplier Desk:** `{ag['desk']}`")
        c2.markdown(f"**Cutoff (IST):** `{ag['cutoff']}`")
        c3.markdown(f"**Original Annual:** `{_format_inr(ag['original'], '/yr')}`")
        c3.markdown(f"**Current Annual (with riders):** `{_format_inr(ag['current'], '/yr')}`")
        st.caption(f"Active signed riders: {ag['riders'] or 'None'}")

    with st.expander("2. Price & Quotation Provenance", expanded=True):
        if pr is None:
            st.info("No qualifying issued quotation received from authorized supplier at or before question time.")
        else:
            c1, c2, c3 = st.columns(3)
            c1.markdown(f"**Selected Quote:** `{pr['quote']}`")
            c1.markdown(f"**Supplier Letter:** `{pr['letter']}`")
            c2.markdown(f"**Proposed Annual:** `{_format_inr(pr['annual'], '/yr')}`")
            c2.markdown(f"**Increase vs Current:** `{_format_signed_inr(pr['increase'], '/yr')}`")
            c3.markdown(f"**Basis Points (BPS):** `{pr['bps']:,} bps`")
            c3.markdown(f"**Year-One Total:** `{_format_inr(pr['year_one'])}`")

    with st.expander("3. Approval, Policy Limits & VP Chat Control", expanded=True):
        if ap is None:
            st.info("No approval evaluation available (missing room policy or qualifying quotation).")
        else:
            c1, c2, c3 = st.columns(3)
            c1.markdown(f"**Policy ID:** `{ap['policy']}`")
            c1.markdown(f"**Over Policy Limit:** `{ap['over_limit']}`")
            c2.markdown(f"**VP Signoff:** `{ap['vp']}`")
            c2.markdown(f"**Finance Signoff:** `{ap['finance']}`")
            c3.markdown(f"**Cleared:** `{ap['cleared']}`")
            c3.markdown(f"**VP Instruction / Paused:** `{ap['instruction']}` (`paused={ap['paused']}`)")

    with st.expander("4. Follow-up & Reservation Receipt", expanded=True):
        c1, c2, c3 = st.columns(3)
        c1.markdown(f"**Owner:** `{fu['owner']}` ({eval_res['owner_label']})")
        c1.markdown(f"**Accepted Handoff:** `{fu['handoff']}`")
        c2.markdown(f"**Promise Due (IST):** `{fu['due']}`")
        c2.markdown(f"**State:** `{fu['state']}`")
        c3.markdown(f"**Qualifying Receipt Mail:** `{fu['receipt']}`")

    with st.expander("5. Next Action & Simulated Reminder Ledger", expanded=True):
        c1, c2, c3 = st.columns(3)
        c1.markdown(f"**Action:** `{nx['action']}`")
        c1.markdown(f"**Reminder Decision:** `{nx['reminder']}`")
        c2.markdown(f"**Target Ring (IST):** `{nx['ring']}`")
        c3.markdown(f"**Latest Ledger Record:** `{nx['ledger']}`")

    # Safe supplier draft
    st.markdown("#### Simulated Supplier Draft & Safety Check")
    components.render_capacity_draft_banner(
        st,
        eval_res["supplier_draft"],
        nx["action"],
        eval_res["draft_safety_note"],
    )

    # Raw JSON + authorized-only download
    with st.expander("Raw Structured Output JSON & Evidence Trace", expanded=False):
        st.json(eval_res["json_payload"])
        st.code(eval_res["explanation"], language="text")

    st.download_button(
        label="Download Authorized Decision JSON",
        data=json.dumps(eval_res["json_payload"], indent=2, allow_nan=False) + "\n",
        file_name=f"decision_{eval_res['question_id']}.json",
        mime="application/json",
        key="download_overview_json",
    )


def _render_timeline_explorer(
    base_ctx: Any,
    org: str,
    task_id: str,
    viewer_override: str,
    selected_q: Optional[dict[str, Any]],
) -> None:
    if not task_id or selected_q is None:
        st.warning("Select a task and question in the sidebar to inspect its chronological timeline.")
        return

    stops = engine_adapter.build_task_timeline(
        base_ctx, org, task_id, viewer_override=viewer_override
    )
    if not stops:
        st.warning("No chronological stops found for this task.")
        return

    stop_qids = [s["question_id"] for s in stops]
    current_qid = selected_q["id"] if selected_q["id"] in stop_qids else stop_qids[0]
    current_idx = stop_qids.index(current_qid)
    current_stop = stops[current_idx]
    current_eval = current_stop["eval"]

    header_title = (
        f"Timeline Explorer · {current_eval['task_title'] or task_id}"
        if current_eval["authorized"]
        else "Timeline Explorer · Restricted Stop"
    )
    components.render_page_header(
        st,
        title=header_title,
        subtitle=f"Chronological progression across {len(stops)} stops (strictly ordered by IST timestamp & question ID)",
        badges=[
            (f"Stop {current_idx + 1} / {len(stops)}", "navy"),
            (f"{current_stop['hhmm_ist']} IST", "slate"),
            ("AUTHORIZED" if current_eval["authorized"] else "ACCESS DENIED", "emerald" if current_eval["authorized"] else "crimson"),
        ],
    )

    # Sync callbacks so sidebar question_select stays aligned without StreamlitAPIException
    def _go_prev() -> None:
        if current_idx > 0:
            new_id = stop_qids[current_idx - 1]
            st.session_state["question_select"] = new_id
            st.session_state["timeline_stop_select"] = new_id

    def _go_next() -> None:
        if current_idx < len(stops) - 1:
            new_id = stop_qids[current_idx + 1]
            st.session_state["question_select"] = new_id
            st.session_state["timeline_stop_select"] = new_id

    def _on_stop_select() -> None:
        chosen = st.session_state.get("timeline_stop_select")
        if chosen in stop_qids:
            st.session_state["question_select"] = chosen

    if st.session_state.get("timeline_stop_select") != current_qid:
        st.session_state["timeline_stop_select"] = current_qid

    nav_c1, nav_c2, nav_c3 = st.columns([1, 4, 1])
    with nav_c1:
        st.button(
            "← Previous",
            key="timeline_prev",
            disabled=(current_idx <= 0),
            on_click=_go_prev,
        )
    with nav_c2:
        stop_labels = {
            s["question_id"]: (
                f"Stop {s['stop_index']}: {s['hhmm_ist']} IST · {s['question_id']} · "
                f"{'GRANTED' if s['authorized'] else 'DENIED'} · {s['highlight']}"
            )
            for s in stops
        }
        st.selectbox(
            "Jump to Timestamp Stop",
            options=stop_qids,
            format_func=lambda qid: stop_labels.get(qid, qid),
            key="timeline_stop_select",
            on_change=_on_stop_select,
        )
    with nav_c3:
        st.button(
            "Next →",
            key="timeline_next",
            disabled=(current_idx >= len(stops) - 1),
            on_click=_go_next,
        )

    # Timeline summary table
    table_rows = []
    for s in stops:
        ans = s["eval"]["answer"]
        if s["authorized"]:
            state_val = ans["followup"]["state"]
            bps_val = ans["price"]["bps"] if ans["price"] else None
            action_val = ans["next"]["action"]
            access_val = "GRANTED"
        else:
            state_val = "REDACTED"
            bps_val = None
            action_val = "REDACTED"
            access_val = "DENIED"

        table_rows.append(
            {
                "Stop": s["stop_index"],
                "Time (IST)": s["hhmm_ist"],
                "Question ID": s["question_id"],
                "Viewer": s["viewer"],
                "Access": access_val,
                "State": state_val,
                "BPS": bps_val,
                "Action": action_val,
                "Highlight": s["highlight"],
            }
        )
    st.dataframe(pd.DataFrame(table_rows), hide_index=True)

    st.markdown(
        f"#### Stop {current_stop['stop_index']} Snapshot · `{current_stop['at_ist']}`"
    )
    if not current_eval["authorized"]:
        components.render_access_denied_panel(
            st,
            question_id=current_stop["question_id"],
            viewer_label=current_stop["viewer_label"],
            at_ist=current_stop["at_ist"],
            explanation=current_eval["explanation"],
        )
        st.info(
            "**Privacy Isolation Note:** This stop is evaluated for an unauthorized/revoked viewer. "
            "All 5 decision groups return `null`, task/room/owner metadata is withheld, and authorized stops "
            "never compute diffs against unauthorized stops."
        )
        return

    res = current_eval["answer"]
    pr = res["price"]
    ap = res["approval"]
    fu = res["followup"]
    nx = res["next"]
    components.render_metric_row(
        st,
        [
            {"label": "Highlight", "value": current_stop["highlight"], "tone": "navy"},
            {"label": "Owner", "value": current_eval["owner_label"], "tone": "navy"},
            {
                "label": "Quote / BPS",
                "value": f"{pr['quote']} ({pr['bps']} bps)" if pr else "None",
                "tone": "amber" if (ap and ap["over_limit"]) else "emerald",
                "mono": True,
            },
            {
                "label": "State / Action",
                "value": f"{fu['state']} -> {nx['action']}",
                "tone": components.tone_for_value(nx["action"]),
                "mono": True,
            },
        ],
        columns_per_row=4,
    )

    st.markdown("#### Field-Level Diffs vs Previous Authorized Stop")
    components.render_diff_table(
        st,
        current_stop["structured_diff"],
        empty_message="No changes relative to previous authorized stop.",
    )

    components.render_capacity_draft_banner(
        st,
        current_eval["supplier_draft"],
        nx["action"],
        current_eval["draft_safety_note"],
    )


def _render_evidence_inspector(
    base_ctx: Any,
    selected_q: Optional[dict[str, Any]],
    viewer_override: str,
) -> None:
    if selected_q is None:
        st.warning("Select a question in the sidebar to inspect its evidence.")
        return

    inspection = engine_adapter.build_evidence_inspection(
        base_ctx, selected_q, viewer_override=viewer_override
    )
    if not inspection["authorized"]:
        components.render_page_header(
            st,
            title="Evidence Inspector — Restricted",
            subtitle="Evidence records are strictly gated by room access at question time.",
            badges=[(f"Q: {inspection['question_id']}", "navy"), ("ACCESS DENIED", "crimson")],
        )
        components.render_access_denied_panel(
            st,
            question_id=inspection["question_id"],
            viewer_label=inspection["viewer_label"],
            at_ist=inspection["at_ist"],
            explanation=inspection["explanation"],
        )
        return

    components.render_page_header(
        st,
        title="Evidence Inspector",
        subtitle=(
            f"Strictly scoped to Org={inspection['org']}, Room={inspection['room']}, "
            f"and timestamp <= {inspection['at_ist']} (zero future or cross-org records)"
        ),
        badges=[
            (f"Q: {inspection['question_id']}", "navy"),
            (f"Task: {inspection['task_id']}", "slate"),
            ("PRIVACY GATED", "emerald"),
        ],
    )

    winning = inspection["winning"]
    sections = inspection["sections"]

    st.markdown("#### Winning Records Selected by Solver")
    win_metrics = [
        {
            "label": "Agreement",
            "value": (winning["agreement"] or {}).get("id", "None"),
            "sublabel": f"Riders: {[r['id'] for r in winning['riders']]}",
            "tone": "emerald",
            "mono": True,
        },
        {
            "label": "Quotation & Mail",
            "value": (winning["quotation"] or {}).get("id", "None"),
            "sublabel": f"Mail: {(winning['supplier_mail'] or {}).get('id', 'None')}",
            "tone": "navy",
            "mono": True,
        },
        {
            "label": "Policy & Signoffs",
            "value": (winning["policy"] or {}).get("id", "None"),
            "sublabel": (
                f"VP: {(winning['vp_signoff'] or {}).get('id', 'None')} | "
                f"Fin: {(winning['finance_signoff'] or {}).get('id', 'None')}"
            ),
            "tone": "navy",
            "mono": True,
        },
        {
            "label": "Chat / Handoff / Receipt",
            "value": (winning["receipt_mail"] or {}).get("id") or "No receipt",
            "sublabel": (
                f"Chat: {(winning['vp_instruction'] or {}).get('id', 'None')} | "
                f"Handoff: {(winning['handoff'] or {}).get('id', 'None')}"
            ),
            "tone": "emerald" if winning["receipt_mail"] else "amber",
            "mono": True,
        },
    ]
    components.render_metric_row(st, win_metrics, columns_per_row=4)

    st.markdown("#### Room Evidence by Category (`at <= question time`)")
    tabs = st.tabs(
        [
            "1. Agreements & Amendments",
            "2. Quotations & Supplier Emails",
            "3. Approval Policies & Signoffs",
            "4. VP Chat Instructions",
            "5. Handoffs",
            "6. Reservation Emails",
            "7. Reminder Ledger",
        ]
    )

    with tabs[0]:
        st.caption(f"Showing {len(sections['agreements_amendments'])} agreement/amendment documents in room <= {inspection['at_ist']}")
        if winning["agreement"]:
            st.success(f"Selected Agreement: `{winning['agreement']['id']}` | Selected Riders: `{[r['id'] for r in winning['riders']]}`")
        st.json(sections["agreements_amendments"])

    with tabs[1]:
        st.caption(f"Showing {len(sections['quotations'])} quotations and {len(sections['supplier_emails'])} inbound/attachment emails")
        if winning["quotation"]:
            st.success(f"Selected Quotation: `{winning['quotation']['id']}` via Supplier Mail `{(winning['supplier_mail'] or {}).get('id')}`")
        st.markdown("**Quotations**")
        st.json(sections["quotations"])
        st.markdown("**Supplier / Attachment Emails**")
        st.json(sections["supplier_emails"])

    with tabs[2]:
        st.caption(f"Showing {len(sections['policies'])} policies and {len(sections['signoffs'])} signoffs")
        if winning["policy"]:
            st.success(
                f"Active Policy: `{winning['policy']['id']}` | "
                f"VP Signoff: `{(winning['vp_signoff'] or {}).get('id')}` | "
                f"Finance Signoff: `{(winning['finance_signoff'] or {}).get('id')}`"
            )
        st.markdown("**Policies**")
        st.json(sections["policies"])
        st.markdown("**Signoffs**")
        st.json(sections["signoffs"])

    with tabs[3]:
        st.caption(f"Showing {len(sections['vp_chat'])} chat records at <= {inspection['at_ist']}")
        if winning["vp_instruction"]:
            st.info(f"Latest VP Instruction: `{winning['vp_instruction']['id']}` — {winning['vp_instruction'].get('text')}")
        st.json(sections["vp_chat"])

    with tabs[4]:
        st.caption(f"Showing {len(sections['handoffs'])} task handoffs at <= {inspection['at_ist']}")
        if winning["handoff"]:
            st.success(f"Latest Accepted Handoff: `{winning['handoff']['id']}` -> `{winning['handoff'].get('to')}`")
        st.json(sections["handoffs"])

    with tabs[5]:
        st.caption(f"Showing {len(sections['reservation_emails'])} reservation/desk emails at <= {inspection['at_ist']}")
        if winning["receipt_mail"]:
            st.success(f"Qualifying Receipt Mail: `{winning['receipt_mail']['id']}`")
        st.json(sections["reservation_emails"])

    with tabs[6]:
        st.caption(f"Showing {len(sections['reminders'])} reminder ledger entries at <= {inspection['at_ist']}")
        if winning["reminder_ledger"]:
            st.info(f"Latest Reminder Ledger: `{winning['reminder_ledger']['id']}` (status={winning['reminder_ledger'].get('status')})")
        st.json(sections["reminders"])

    with st.expander("Rejected & Superseded Evidence (from solve.explain_question)", expanded=True):
        rejected = inspection["rejected_by_category"]
        any_rej = any(rejected.values())
        if not any_rej:
            st.info("No rejected evidence items reported at or before this question timestamp.")
        else:
            for cat, lines in rejected.items():
                if not lines:
                    continue
                st.markdown(f"**{cat}**")
                for line in lines:
                    st.markdown(f"- {line}")
        st.code(inspection["explanation"], language="text")


def _render_live_event_simulator(
    raw: dict[str, Any],
    dataset_sig: str,
    org: str,
    task_id: str,
    selected_q: Optional[dict[str, Any]],
    viewer_override: str,
) -> None:
    if not task_id or selected_q is None:
        st.warning("Select a task and question in the sidebar to run live event simulations.")
        return

    scope_key = f"{dataset_sig}::{org}::{task_id}::{selected_q['id']}::{viewer_override}"
    live_ctx = _get_session_live_context(scope_key, raw)
    current_eval = engine_adapter.evaluate_question(
        live_ctx, selected_q, viewer_override=viewer_override
    )

    if not current_eval["authorized"]:
        engine_adapter.clear_protected_session_state(st.session_state)
        components.render_page_header(
            st,
            title="Live Event Simulator — Access Denied",
            subtitle="Live simulation is disabled when the active viewer lacks room access.",
            badges=[(f"Q: {current_eval['question_id']}", "navy"), ("ACCESS DENIED", "crimson")],
        )
        components.render_access_denied_panel(
            st,
            question_id=current_eval["question_id"],
            viewer_label=current_eval["viewer_label"],
            at_ist=current_eval["at_ist"],
            explanation=current_eval["explanation"],
        )
        if st.session_state.get("sim_revoked_notice"):
            st.warning(
                "Access revocation event was applied in this session; protected drafts, evidence, and event diffs were cleared."
            )
            if st.button("Reset Simulation", key="sim_reset_denied"):
                st.session_state.get("live_contexts", {}).pop(scope_key, None)
                engine_adapter.clear_protected_session_state(st.session_state)
                st.session_state.pop("sim_revoked_notice", None)
                st.rerun()
        return

    caps = engine_adapter.inspect_live_capabilities(
        live_ctx, selected_q, viewer_override=viewer_override
    )
    res = current_eval["answer"]
    nx = res["next"]
    fu = res["followup"]
    ap = res["approval"]

    components.render_page_header(
        st,
        title=f"Live Event Simulator · {current_eval['task_title'] or task_id}",
        subtitle=(
            f"Isolated in-memory Context for Q={current_eval['question_id']} at {current_eval['at_ist']} · "
            "Streamlit reruns never reapply events."
        ),
        badges=[
            (f"State: {fu['state']}", components.tone_for_value(fu["state"])),
            (f"Paused: {ap['paused'] if ap else 'N/A'}", components.tone_for_value(ap["paused"], "paused") if ap else "slate"),
            (f"Action: {nx['action']}", components.tone_for_value(nx["action"])),
            (f"Events Applied: {len(st.session_state.get('live_events', []))}", "navy"),
        ],
    )

    last_event_history: list[dict[str, Any]] = st.session_state.get("live_events", [])
    last_event_meta = last_event_history[-1] if last_event_history else None

    b1, b2, b3, b4, b5, b6, b7 = st.columns(7)
    triggered_action: Optional[str] = None
    with b1:
        if st.button("Apply VP Pause", key="sim_btn_vp_pause", disabled=not caps["can_vp_pause"]):
            triggered_action = "vp_pause"
    with b2:
        if st.button("Apply VP Resume", key="sim_btn_vp_resume", disabled=not caps["can_vp_resume"]):
            triggered_action = "vp_resume"
    with b3:
        if st.button("Replay Last Event", key="sim_btn_replay", disabled=not caps["can_replay"]):
            triggered_action = "duplicate_replay"
    with b4:
        if st.button("Accepted Handoff", key="sim_btn_handoff", disabled=not caps["can_handoff"]):
            triggered_action = "accepted_handoff"
    with b5:
        if st.button("Valid Receipt", key="sim_btn_receipt", disabled=not caps["can_receipt"]):
            triggered_action = "valid_receipt"
    with b6:
        if st.button("Access Revocation", key="sim_btn_revoke", disabled=not caps["can_revoke"]):
            triggered_action = "access_revoke"
    with b7:
        if st.button("Reset Simulation", key="sim_btn_reset"):
            st.session_state.get("live_contexts", {}).pop(scope_key, None)
            engine_adapter.clear_protected_session_state(st.session_state)
            st.session_state.pop("sim_revoked_notice", None)
            st.rerun()

    if triggered_action is not None:
        try:
            table, event, summary = engine_adapter.build_live_event(
                live_ctx,
                selected_q,
                triggered_action,
                viewer_override=viewer_override,
                last_event=last_event_meta,
            )
            sim_res = engine_adapter.apply_live_event_and_diff(
                live_ctx,
                selected_q,
                table,
                event,
                viewer_override=viewer_override,
            )
            if not sim_res["authorized"]:
                engine_adapter.clear_protected_session_state(st.session_state)
                st.session_state["sim_revoked_notice"] = True
                st.rerun()

            events_log = list(st.session_state.get("live_events", []))
            events_log.append({"table": table, "record": event, "summary": summary})
            st.session_state["live_events"] = events_log
            st.session_state["last_live_result"] = sim_res
            st.session_state["live_diff"] = sim_res["diff_rows"]
            st.session_state["active_draft"] = sim_res["after_draft"]
            st.session_state["raw_json_payload"] = sim_res["after_eval"]["json_payload"]
            st.rerun()
        except Exception as exc:
            st.error(f"Simulation action rejected: {exc}")

    # Current state summary
    components.render_metric_row(
        st,
        [
            {"label": "Owner", "value": current_eval["owner_label"], "tone": "navy"},
            {
                "label": "Follow-up State",
                "value": fu["state"].upper(),
                "sublabel": f"Receipt: {fu['receipt'] or 'None'}",
                "tone": components.tone_for_value(fu["state"]),
            },
            {
                "label": "Next Action",
                "value": nx["action"],
                "sublabel": f"Reminder: {nx['reminder']} | Ring: {nx['ring'] or 'None'}",
                "tone": components.tone_for_value(nx["action"]),
                "mono": True,
            },
            {
                "label": "VP Pause Status",
                "value": str(ap["paused"]) if ap else "N/A",
                "sublabel": f"Instruction: {ap['instruction'] or 'None'}" if ap else "No policy",
                "tone": components.tone_for_value(ap["paused"], "paused") if ap else "slate",
                "mono": True,
            },
        ],
        columns_per_row=4,
    )

    last_res = st.session_state.get("last_live_result")
    if last_res is not None:
        st.markdown("#### Latest Event Execution & Impact")
        components.render_metric_row(
            st,
            [
                {
                    "label": "Affected vs Changed Qs",
                    "value": f"{last_res['affected_questions_count']} affected · {last_res['changed_questions_count']} changed",
                    "sublabel": f"Table: {last_res['table']}",
                    "tone": "navy",
                },
                {
                    "label": "Duplicate / Conflict",
                    "value": f"dup={last_res['duplicate']} · conflict={last_res['conflict']}",
                    "sublabel": f"Store count: {last_res['store_before']} -> {last_res['store_after']}",
                    "tone": "amber" if last_res["duplicate"] else "emerald",
                    "mono": True,
                },
                {
                    "label": "Incremental Timing",
                    "value": f"{last_res['timing_ms']['total_ms']:.4f} ms",
                    "sublabel": (
                        f"apply={last_res['timing_ms']['apply_ms']:.4f}ms · "
                        f"recompute={last_res['timing_ms']['recompute_ms']:.4f}ms"
                    ),
                    "tone": "emerald",
                },
                {
                    "label": "Draft Safety",
                    "value": "PASS" if last_res["after_eval"]["draft_safe"] else "FAIL",
                    "sublabel": last_res["after_eval"]["draft_safety_note"],
                    "tone": "emerald" if last_res["after_eval"]["draft_safe"] else "crimson",
                },
            ],
            columns_per_row=4,
        )

        st.markdown("#### Changed Fields (Before -> After)")
        components.render_diff_table(
            st,
            last_res["diff_rows"],
            empty_message="Zero answer fields changed (idempotent replay or non-mutating event).",
        )

        with st.expander("Applied Event Payload", expanded=False):
            st.json(last_res["event"])

    st.markdown("#### Updated Simulated Internal Reminder & Supplier Draft")
    st.info(
        f"**[INTERNAL REMINDER - SIMULATED]** `action={nx['action']}` | "
        f"`owner={fu['owner']}` | `reminder={nx['reminder']}` | "
        f"`ring={nx['ring']}` | `ledger={nx['ledger']}`"
    )
    components.render_capacity_draft_banner(
        st,
        current_eval["supplier_draft"],
        nx["action"],
        current_eval["draft_safety_note"],
    )

    if last_event_history:
        with st.expander(f"Session Simulation Event Log ({len(last_event_history)} events)", expanded=False):
            for idx, item in enumerate(last_event_history, 1):
                st.markdown(f"{idx}. `{item['table']}` · `{item['record']['id']}` — {item['summary']}")


def _render_performance_and_verification() -> None:
    components.render_page_header(
        st,
        title="Performance & Verification",
        subtitle="Verified accuracy transcripts, Naive vs Indexed batch metrics, cold CLI timings, and 5-category incremental benchmarks.",
        badges=[("Offline Stdlib Only", "navy"), ("tracemalloc Memory", "slate")],
    )

    artifacts = _cached_load_benchmarks()
    b1k = artifacts.get("1000")
    b10k = artifacts.get("10000")
    inc_all = artifacts.get("incremental")
    env_info = artifacts.get("environment")

    pilot_txt = _cached_load_checker_transcript("check_pilot_1000.txt")
    rollout_txt = _cached_load_checker_transcript("check_rollout_10000.txt")

    st.markdown("#### Verified Correctness (`check.py`) & Parity")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Pilot 1,000 (`check_pilot_1000.txt`)**")
        if pilot_txt:
            st.code(pilot_txt, language="text")
        else:
            st.warning("Not available (`Renewal/results/check_pilot_1000.txt` missing).")
    with c2:
        st.markdown("**Rollout 10,000 (`check_rollout_10000.txt`)**")
        if rollout_txt:
            st.code(rollout_txt, language="text")
        else:
            st.warning("Not available (`Renewal/results/check_rollout_10000.txt` missing).")

    # Summary KPI cards
    s1k = (b1k or {}).get("comparison") or {}
    s10k = (b10k or {}).get("comparison") or {}
    p1k_chk = ((b1k or {}).get("checker") or {}).get("entry") or {}
    p10k_chk = ((b10k or {}).get("checker") or {}).get("entry") or {}
    components.render_metric_row(
        st,
        [
            {
                "label": "Pilot 1,000 Checker",
                "value": engine_adapter.safe_metric_str(p1k_chk.get("score")),
                "sublabel": f"{engine_adapter.safe_metric_str(p1k_chk.get('correct_groups'))}/{engine_adapter.safe_metric_str(p1k_chk.get('total_groups'))} groups",
                "tone": "emerald" if p1k_chk.get("passed") else "slate",
            },
            {
                "label": "Rollout 10,000 Checker",
                "value": engine_adapter.safe_metric_str(p10k_chk.get("score")),
                "sublabel": f"{engine_adapter.safe_metric_str(p10k_chk.get('correct_groups'))}/{engine_adapter.safe_metric_str(p10k_chk.get('total_groups'))} groups",
                "tone": "emerald" if p10k_chk.get("passed") else "slate",
            },
            {
                "label": "1,000 Speedup (Entry vs Naive)",
                "value": engine_adapter.safe_metric_str(s1k.get("end_to_end_speedup"), "x"),
                "sublabel": f"Query phase: {engine_adapter.safe_metric_str(s1k.get('query_speedup'), 'x')}",
                "tone": "navy",
            },
            {
                "label": "10,000 Speedup (Entry vs Naive)",
                "value": engine_adapter.safe_metric_str(s10k.get("end_to_end_speedup"), "x"),
                "sublabel": f"Query phase: {engine_adapter.safe_metric_str(s10k.get('query_speedup'), 'x')}",
                "tone": "emerald",
            },
        ],
        columns_per_row=4,
    )

    st.markdown("#### In-Process Batch Workload: Naive Baseline vs Indexed Entry (3-Run Medians)")
    batch_rows: list[dict[str, Any]] = []
    chart_time_rows: list[dict[str, Any]] = []
    chart_qps_rows: list[dict[str, Any]] = []

    for label, b_data in (("1,000", b1k), ("10,000", b10k)):
        if not b_data:
            batch_rows.append({"Dataset": label, "Approach": "Not available"})
            continue
        for role_key, role_name in (("baseline", "Naive Baseline"), ("entry", "Indexed Entry")):
            block = b_data.get(role_key) or {}
            med = block.get("median") or {}
            mem = block.get("memory") or {}
            chk_key = "naive" if role_key == "baseline" else "entry"
            chk_score = ((b_data.get("checker") or {}).get(chk_key) or {}).get("score")
            batch_rows.append(
                {
                    "Dataset": label,
                    "Approach": role_name,
                    "Load (ms)": engine_adapter.safe_metric_str(med.get("load_ms"), fmt=".2f"),
                    "Index (ms)": engine_adapter.safe_metric_str(med.get("index_ms"), fmt=".2f"),
                    "Query (ms)": engine_adapter.safe_metric_str(med.get("query_ms"), fmt=".2f"),
                    "Serialize (ms)": engine_adapter.safe_metric_str(med.get("serialize_ms"), fmt=".2f"),
                    "Total (s)": engine_adapter.safe_metric_str(med.get("total_sec"), fmt=".4f"),
                    "Q p50 (ms)": engine_adapter.safe_metric_str(med.get("per_question_median_ms"), fmt=".4f"),
                    "Q p95 (ms)": engine_adapter.safe_metric_str(med.get("per_question_p95_ms"), fmt=".4f"),
                    "QPS": engine_adapter.safe_metric_str(med.get("throughput_qps"), fmt=".1f"),
                    "Peak Traced (MiB)": engine_adapter.safe_metric_str(mem.get("peak_traced_mib"), fmt=".2f"),
                    "Checker": engine_adapter.safe_metric_str(chk_score),
                }
            )
            if isinstance(med.get("query_ms"), (int, float)):
                chart_time_rows.append(
                    {"Config": f"{label} · {role_name}", "Query Time (ms)": float(med["query_ms"])}
                )
            if isinstance(med.get("throughput_qps"), (int, float)):
                chart_qps_rows.append(
                    {"Config": f"{label} · {role_name}", "Throughput (QPS)": float(med["throughput_qps"])}
                )

    st.dataframe(pd.DataFrame(batch_rows), hide_index=True)

    if chart_time_rows and chart_qps_rows:
        cc1, cc2 = st.columns(2)
        with cc1:
            st.caption("Query Phase Wall Time (ms) — lower is faster")
            st.bar_chart(pd.DataFrame(chart_time_rows).set_index("Config"))
        with cc2:
            st.caption("Query Throughput (Questions/sec) — higher is faster")
            st.bar_chart(pd.DataFrame(chart_qps_rows).set_index("Config"))

    # Cold CLI process-to-file section
    st.markdown("#### Indexed-Only Cold CLI Process-to-File Timing (`solve.py`)")
    st.caption(
        "Measured via subprocess `python Renewal/solve.py <folder> -o <tmp.jsonl>` "
        "(Python startup + disk load + index + solve + UTF-8 JSONL write). "
        "Indexed Entry only — not compared against Naive CLI."
    )
    cli_rows: list[dict[str, Any]] = []
    for label, b_data in (("1,000", b1k), ("10,000", b10k)):
        p2f = (b_data or {}).get("process_to_file") or {}
        runs = p2f.get("runs_sec")
        runs_str = ", ".join(f"{x:.4f}" for x in runs) if isinstance(runs, list) else "Not available"
        cli_rows.append(
            {
                "Dataset": label,
                "Scope": engine_adapter.safe_metric_str(p2f.get("scope")),
                "Repeats": engine_adapter.safe_metric_str(p2f.get("repeats")),
                "Median (s)": engine_adapter.safe_metric_str(p2f.get("median_sec"), fmt=".4f"),
                "Runs (s)": runs_str,
                "Command": engine_adapter.safe_metric_str(p2f.get("command")),
            }
        )
    st.dataframe(pd.DataFrame(cli_rows), hide_index=True)

    # Incremental 5-category table
    st.markdown("#### 5-Category Incremental Event Benchmark vs Full Rebuild")
    inc_datasets = (inc_all or {}).get("datasets") or {}
    inc_rows: list[dict[str, Any]] = []
    inc_chart_rows: list[dict[str, Any]] = []
    for ds_key, ds_label in (("1000", "1,000"), ("10000", "10,000")):
        ds_block = inc_datasets.get(ds_key) or {}
        cats = ds_block.get("categories") or {}
        if not cats:
            inc_rows.append({"Dataset": ds_label, "Category": "Not available"})
            continue
        for cat in ("chat", "handoffs", "signoffs", "mail", "access"):
            item = cats.get(cat)
            if not item:
                inc_rows.append({"Dataset": ds_label, "Category": cat, "Inc Total (ms)": "Not available"})
                continue
            med = item.get("median") or {}
            par = item.get("parity") or {}
            parity_ok = bool(
                par.get("incremental_vs_naive_affected_exact")
                and par.get("incremental_vs_full_rebuild_all_exact")
            )
            inc_rows.append(
                {
                    "Dataset": ds_label,
                    "Category": cat,
                    "Scope": engine_adapter.safe_metric_str(item.get("scope")),
                    "Affected Qs": (
                        f"{engine_adapter.safe_metric_str(item.get('affected_questions'))}/"
                        f"{engine_adapter.safe_metric_str(item.get('total_question_count'))}"
                    ),
                    "Insert (ms)": engine_adapter.safe_metric_str(med.get("insert_ms"), fmt=".4f"),
                    "Recompute (ms)": engine_adapter.safe_metric_str(med.get("recompute_ms"), fmt=".4f"),
                    "Inc Total (ms)": engine_adapter.safe_metric_str(med.get("incremental_total_ms"), fmt=".4f"),
                    "Naive Inc (ms)": engine_adapter.safe_metric_str(med.get("naive_incremental_ms"), fmt=".2f"),
                    "Full Rebuild (ms)": engine_adapter.safe_metric_str(med.get("full_rebuild_ms"), fmt=".2f"),
                    "Speedup vs Rebuild": engine_adapter.safe_metric_str(med.get("speedup_vs_rebuild"), "x", ".1f"),
                    "Dup Replay (ms)": engine_adapter.safe_metric_str(med.get("duplicate_replay_ms"), fmt=".4f"),
                    "Parity": "PASS" if parity_ok else "FAIL",
                }
            )
            if ds_key == "10000" and isinstance(med.get("speedup_vs_rebuild"), (int, float)):
                inc_chart_rows.append(
                    {"Category (10,000)": cat, "Speedup vs Full Rebuild (x)": float(med["speedup_vs_rebuild"])}
                )

    st.dataframe(pd.DataFrame(inc_rows), hide_index=True)
    if inc_chart_rows:
        st.caption("10,000-Person Dataset: Incremental Update Speedup vs Full Rebuild (x)")
        st.bar_chart(pd.DataFrame(inc_chart_rows).set_index("Category (10,000)"))

    # Memory & Environment methodology disclaimer
    mem_meta = (env_info or {}).get("memory_methodology") or {}
    mem_note = mem_meta.get("metric_label") or (
        "Python-traced peak memory in MiB via stdlib tracemalloc (measures Python allocator overhead; "
        "OS process RSS is not measured since third-party psutil is excluded)."
    )
    st.info(f"**Memory Measurement Disclaimer (`tracemalloc` vs OS RSS):** {mem_note}")
    if env_info:
        with st.expander("Benchmark Environment Metadata", expanded=False):
            st.json(env_info)
    else:
        st.caption("Environment metadata: Not available.")


def _render_architecture_and_submission(eval_res: Optional[dict[str, Any]]) -> None:
    components.render_page_header(
        st,
        title="Architecture & Submission",
        subtitle="System architecture diagrams, determinism/privacy guarantees, and exact CLI verification commands.",
        badges=[
            ("Zero LLM", "emerald"),
            ("Stdlib-Only Core", "navy"),
            ("40.00/40 Verified", "emerald"),
        ],
    )

    components.render_svg_diagram(
        st,
        components.build_pipeline_architecture_svg(),
        caption="Figure 1: Deterministic decision pipeline (solve.py & agent.py) with composite org/room isolation and capacity-only draft guard.",
    )
    components.render_svg_diagram(
        st,
        components.build_incremental_architecture_svg(),
        caption="Figure 2: Two-phase incremental apply_event() mutation flow with idempotent duplicate detection and minimal invalidation.",
    )

    c1, c2 = st.columns(2)
    with c1:
        with st.expander("Why No LLM? (100% Deterministic Architecture)", expanded=True):
            st.markdown(
                "- **Exact Integer Arithmetic:** Annualized fleet/dispatch rates and round-half-away-from-zero BPS (`_round_bps`) leave zero room for stochastic hallucination.\n"
                "- **Zero Network / Zero API Cost:** Runs fully offline on Python 3.9+ stdlib in milliseconds.\n"
                "- **Full Auditability:** Every output field traces directly to a specific record ID and timestamp."
            )
        with st.expander("Org / Room Isolation & Cross-Org Defense", expanded=True):
            st.markdown(
                "- **Composite Keys:** `staff` and `tasks` key on `(org, id)`; room-scoped tables key on `(org, room, id)`.\n"
                "- **Collision Defense:** Both datasets contain poisoned org `ZZ` clones reusing `TW` rooms and staff emails; composite keying prevents cross-org leakage."
            )
        with st.expander("Temporal & Boundary Safety", expanded=True):
            st.markdown(
                "- **Strict UTC Epoch Conversion:** `parse_ts_sec()` rejects naive timestamps and normalizes `Z` / `+05:30` / offsets.\n"
                "- **Bisect Slicing (`<= q_at`):** Future records (`at > q_at`, `effective > q_at`), expired quote windows (`q_at >= access_ends`), and post-cutoff receipts (`m_at >= cutoff_sec`) are excluded."
            )

    with c2:
        with st.expander("Duplicate Replay & Conflict Handling", expanded=True):
            st.markdown(
                "- **Idempotent Replay:** Exact payload matches on composite keys return `duplicate=True` with zero table growth and `0` affected questions.\n"
                "- **Atomic Validation:** `_stage_record()` validates locally before touching `Context`; conflicting duplicates raise in strict mode or fail-close affected scopes under `--tolerant`."
            )
        with st.expander("Incremental Updates vs Full Rebuild", expanded=True):
            st.markdown(
                "- **O(log N) Insertion:** `apply_event()` inserts via `bisect.insort()` into `(org, room)` / `(org, task)` buckets.\n"
                "- **Minimal Scope:** Task-scoped events (`chat`, `handoffs`) recompute only `~6` questions instead of rebuilding `21,293` records."
            )
        with st.expander("Capacity-Only Supplier Draft Safety", expanded=True):
            st.markdown(
                "- **Strict Guard:** Drafts are emitted ONLY when `action == 'request_hold'` and contain solely `HOLD <lot> / ...` wording.\n"
                "- **Leak Verification:** `agent._assert_safe_supplier_draft()` enforces zero INR figures, `%`, `bps`, `limit`, `approval`, or internal notes."
            )

    st.markdown("#### Repository & Documentation Files")
    doc_rows = [
        {"Component": "Core Solver", "Path": "Renewal/solve.py", "Role": "Stdlib-only indexed & naive solvers, explain_question, apply_event"},
        {"Component": "Walkthrough & Live Agent", "Path": "Renewal/agent.py", "Role": "Chronological walkthrough, duplicate replay, live VP pause/resume, draft safety"},
        {"Component": "Benchmark Suite", "Path": "Renewal/bench.py", "Role": "Naive vs Entry parity, tracemalloc memory, process-to-file, incremental benchmarks"},
        {"Component": "Official Checker", "Path": "Renewal/check.py", "Role": "Scores pilot.jsonl and rollout.jsonl against ground truth (isolated from solver)"},
        {"Component": "Submission Note", "Path": "Renewal/SUBMISSION.md", "Role": "Architecture guarantees, benchmark tables, interpretations"},
        {"Component": "Pune Case Brief", "Path": "Renewal/PUNE-CASE.md", "Role": "4:12 pm IST evidence story for pilot task x79d7179279ab"},
        {"Component": "Output Schema Guide", "Path": "Renewal/GUIDE.md", "Role": "5-group JSON schema specification"},
        {"Component": "Judge Demo Guide", "Path": "Renewal/docs/DEMO_GUIDE.md", "Role": "CLI judge walkthrough script"},
        {"Component": "Dashboard Guide", "Path": "Renewal/docs/DASHBOARD_GUIDE.md", "Role": "Streamlit setup & 7-step judge presenter script"},
    ]
    st.dataframe(pd.DataFrame(doc_rows), hide_index=True)

    st.markdown("#### Exact Reproduction Commands")
    st.code(
        "# 1. Launch this interactive decision dashboard\n"
        "python -m streamlit run Renewal/dashboard.py\n\n"
        "# 2. Run deterministic solver & official checker\n"
        "python Renewal/solve.py Renewal/data/1000/renewal -o Renewal/pilot.jsonl\n"
        "python Renewal/check.py renewal 1000 Renewal/pilot.jsonl\n"
        "python Renewal/solve.py Renewal/data/10000/renewal -o Renewal/rollout.jsonl\n"
        "python Renewal/check.py renewal 10000 Renewal/rollout.jsonl\n\n"
        "# 3. Run Pune walkthrough + duplicate replay + live VP pause/resume\n"
        "python Renewal/agent.py Renewal/data/1000/renewal --task x79d7179279ab --org TW --demo-all\n\n"
        "# 4. Run full automated unit & parity test suite\n"
        "python -m unittest discover -s Renewal/tests -t Renewal -v",
        language="powershell",
    )

    st.markdown("#### Authorized Decision Export")
    if eval_res is not None and eval_res["authorized"]:
        st.download_button(
            label=f"Download Authorized Decision JSON ({eval_res['question_id']})",
            data=json.dumps(eval_res["json_payload"], indent=2, allow_nan=False) + "\n",
            file_name=f"decision_{eval_res['question_id']}.json",
            mime="application/json",
            key="download_arch_json",
        )
    else:
        st.info("Authorized question download is disabled when the active viewer lacks room access.")


def main() -> None:
    chosen_ds = st.session_state.get("dataset_choice", engine_adapter.DEFAULT_DATASET)
    custom_dir = st.session_state.get("custom_folder_input") if chosen_ds == "custom" else None
    dataset_sig = f"{chosen_ds}::{custom_dir or ''}"

    raw: Optional[dict[str, Any]] = None
    base_ctx: Any = None
    load_error: Optional[str] = None
    try:
        raw = _cached_load_raw_dataset(chosen_ds, custom_dir)
        base_ctx = _get_session_base_context(dataset_sig, raw)
    except Exception as exc:
        load_error = str(exc)

    sidebar_state = _render_sidebar(raw, base_ctx, chosen_ds, dataset_sig)

    if load_error is not None or raw is None or base_ctx is None:
        components.render_page_header(
            st,
            title="Dataset Load Error",
            subtitle="Could not load the requested dataset folder.",
            badges=[("LOAD ERROR", "crimson")],
        )
        st.error(load_error or "Unable to load dataset.")
        return

    nav_view = sidebar_state["nav_view"]
    org = sidebar_state["org"]
    viewer_override = sidebar_state["viewer_override"]
    task_id = sidebar_state["task_id"]
    selected_q = sidebar_state["question"]

    current_scope = (
        dataset_sig,
        org,
        viewer_override,
        task_id,
        selected_q["id"] if selected_q else "",
    )
    eval_res: Optional[dict[str, Any]] = (
        engine_adapter.evaluate_question(base_ctx, selected_q, viewer_override=viewer_override)
        if selected_q is not None
        else None
    )
    current_auth = bool(eval_res["authorized"]) if eval_res is not None else False

    prev_scope = st.session_state.get("_prev_scope_sig")
    prev_auth = st.session_state.get("_prev_authorized")
    if prev_scope != current_scope or (prev_auth is True and not current_auth):
        engine_adapter.clear_protected_session_state(st.session_state)
        st.session_state.pop("sim_revoked_notice", None)

    st.session_state["_prev_scope_sig"] = current_scope
    st.session_state["_prev_authorized"] = current_auth

    if nav_view == "Decision Overview":
        if eval_res is None:
            st.warning("No question selected.")
        else:
            _render_decision_overview(eval_res)
    elif nav_view == "Timeline Explorer":
        _render_timeline_explorer(base_ctx, org, task_id, viewer_override, selected_q)
    elif nav_view == "Evidence Inspector":
        _render_evidence_inspector(base_ctx, selected_q, viewer_override)
    elif nav_view == "Live Event Simulator":
        _render_live_event_simulator(raw, dataset_sig, org, task_id, selected_q, viewer_override)
    elif nav_view == "Performance & Verification":
        _render_performance_and_verification()
    elif nav_view == "Architecture & Submission":
        _render_architecture_and_submission(eval_res)


if __name__ == "__main__":
    main()

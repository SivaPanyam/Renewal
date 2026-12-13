"""Interactive walkthrough and live-replay CLI for the WorkElate Renewal solver."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import re
import sys
from typing import Any, Optional

import solve
from solve import (
    GROUPS,
    answer,
    apply_event,
    explain_question,
    format_ist,
    load_questions,
    load_tables,
    parse_ts_sec,
    prepare,
    register_questions,
)

FORBIDDEN_DRAFT_WORDS = (
    "inr",
    "bps",
    "limit",
    "approval",
    "exception",
    "cleared",
    "pause",
    "internal note",
    "price",
)
_FORBIDDEN_WORD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        term,
        re.compile(r"\b" + r"\s+".join(re.escape(part) for part in term.split()) + r"\b", re.I),
    )
    for term in FORBIDDEN_DRAFT_WORDS
)
_PRICE_PATTERN = re.compile(r"(?:INR|Rs\.?|₹|\$)\s*[0-9]|[0-9]{1,3}(?:,[0-9]{2,3})+|\b\d+/yr\b", re.I)


def _format_hhmm_ist(epoch_sec: int) -> str:
    full_iso = format_ist(epoch_sec)
    # YYYY-MM-DDTHH:MM+05:30 -> HH:MM
    return full_iso[11:16]


def _format_question_json(qid: str, res: dict[str, Any]) -> str:
    return json.dumps({"q": qid, **{g: res[g] for g in GROUPS}}, allow_nan=False)


def _diff_groups(
    prev_res: Optional[dict[str, Any]],
    curr_res: dict[str, Any],
) -> list[str]:
    """Summarize changes across the 5 decision groups relative to the previous authorized stop."""
    if prev_res is None:
        lines: list[str] = []
        for g in GROUPS:
            val = curr_res[g]
            if val is None:
                lines.append(f"  - {g}: None")
            else:
                fields = ", ".join(f"{k}={v!r}" for k, v in val.items())
                lines.append(f"  - {g} (initial): {fields}")
        return lines

    changes: list[str] = []
    for g in GROUPS:
        old_g = prev_res.get(g)
        new_g = curr_res.get(g)
        if old_g == new_g:
            continue
        if old_g is None or new_g is None:
            changes.append(f"  - {g}: {old_g!r} -> {new_g!r}")
            continue
        diffs = []
        for k in new_g:
            if old_g.get(k) != new_g.get(k):
                diffs.append(f"{k}: {old_g.get(k)!r} -> {new_g.get(k)!r}")
        if diffs:
            changes.append(f"  - {g}: " + "; ".join(diffs))

    if not changes:
        return ["  - (no changes relative to previous authorized stop)"]
    return changes


def _assert_safe_supplier_draft(draft: str, res: dict[str, Any]) -> None:
    """Verify supplier draft is strictly capacity-only and leaks no pricing, approval, or internal terms."""
    if "%" in draft:
        raise AssertionError(f"Unsafe term '%' found in supplier draft: {draft!r}")
    for term, pattern in _FORBIDDEN_WORD_PATTERNS:
        if pattern.search(draft):
            raise AssertionError(f"Unsafe term {term!r} found in supplier draft: {draft!r}")
    if _PRICE_PATTERN.search(draft):
        raise AssertionError(f"Price-like figure found in supplier draft: {draft!r}")

    ag = res.get("agreement") or {}
    lot = ag.get("lot") or ""
    if f"HOLD {lot} / " not in draft:
        raise AssertionError(f"Supplier draft missing capacity hold prefix 'HOLD {lot} / ': {draft!r}")

    # Ensure no monetary amounts from agreement/price appear in draft
    pr = res.get("price") or {}
    sensitive_nums = [
        ag.get("original"),
        ag.get("current"),
        pr.get("annual"),
        pr.get("increase"),
        pr.get("year_one"),
    ]
    for num in sensitive_nums:
        if isinstance(num, int) and num > 0:
            if str(num) in draft or f"{num:,}" in draft:
                raise AssertionError(f"Sensitive numeric amount {num} leaked into supplier draft")


def _build_supplier_draft(res: dict[str, Any]) -> Optional[str]:
    """Build capacity-only supplier draft when action == 'request_hold', else return None."""
    nx = res["next"]
    ag = res["agreement"]
    if nx["action"] != "request_hold":
        return None
    lot = ag["lot"]
    desk = ag["desk"]
    cutoff = ag["cutoff"]
    body = (
        f"HOLD {lot} / Please place a temporary capacity hold on Schedule {lot} "
        f"before {cutoff} and confirm receipt."
    )
    draft_text = (
        f"To: {desk}\n"
        f"Subject: Temporary capacity hold - Schedule {lot}\n"
        f"Body: {body}"
    )
    _assert_safe_supplier_draft(draft_text, res)
    return draft_text


def _render_actions(res: dict[str, Any]) -> tuple[list[str], Optional[str]]:
    """Render simulated internal reminder and capacity-only supplier draft (if action == request_hold)."""
    nx = res["next"]
    fu = res["followup"]
    action = nx["action"]

    lines = [
        "[INTERNAL REMINDER - SIMULATED]",
        (
            f"  action={action} | owner={fu['owner']} | reminder={nx['reminder']} | "
            f"ring={nx['ring']} | ledger={nx['ledger']}"
        ),
    ]

    draft_text = _build_supplier_draft(res)
    if draft_text is not None:
        lines.append("[SUPPLIER DRAFT - NOT SENT]")
        for dline in draft_text.splitlines():
            lines.append(f"  {dline}")
    else:
        lines.append(f"[SUPPLIER DRAFT - NOT SENT] None (no external draft for action={action}).")

    return lines, draft_text


def _describe_stop_highlight(
    q_sec: int,
    res: dict[str, Any],
    prev_auth_res: Optional[dict[str, Any]],
) -> str:
    """Summarize the primary state transition or status for a chronological walkthrough stop."""
    if all(res[g] is None for g in GROUPS):
        return "revoked/unauthorized access -> all-null JSON"

    ag = res["agreement"]
    pr = res["price"]
    ap = res["approval"]
    fu = res["followup"]
    nx = res["next"]

    if prev_auth_res is None:
        bps_part = f"{pr['bps']} bps" if pr is not None else "no-quote"
        return f"opening stop -> state={fu['state']}, {bps_part}, action={nx['action']}"

    if prev_auth_res == res:
        cutoff_sec = parse_ts_sec(ag["cutoff"]) if ag and ag.get("cutoff") else None
        if cutoff_sec is not None and q_sec > cutoff_sec:
            return f"unchanged past cutoff ({ag['cutoff']})"
        return "unchanged vs previous authorized stop"

    notes: list[str] = []
    prev_fu = prev_auth_res["followup"]
    prev_pr = prev_auth_res["price"]
    prev_ap = prev_auth_res["approval"]
    prev_nx = prev_auth_res["next"]

    if fu["handoff"] != prev_fu["handoff"] and fu["handoff"] is not None:
        notes.append(f"ownership handoff {fu['handoff']} ({prev_fu['owner']} -> {fu['owner']})")
    if prev_pr is not None and pr is not None and pr["quote"] != prev_pr["quote"]:
        notes.append(f"quotation change {prev_pr['quote']} -> {pr['quote']} ({prev_pr['bps']} -> {pr['bps']} bps)")
    if prev_ap is not None and ap is not None and ap["cleared"] != prev_ap["cleared"]:
        notes.append(
            f"approval change (cleared: {prev_ap['cleared']} -> {ap['cleared']}, "
            f"action: {prev_nx['action']} -> {nx['action']})"
        )
    if fu["receipt"] != prev_fu["receipt"] and fu["receipt"] is not None:
        notes.append(
            f"valid receipt {fu['receipt']} (state={fu['state']}, action={nx['action']}, "
            f"reminder={nx['reminder']}, ring={nx['ring']})"
        )
    elif nx["reminder"] != prev_nx["reminder"]:
        notes.append(f"reminder {prev_nx['reminder']} -> {nx['reminder']}")

    if not notes:
        return f"state={fu['state']}, action={nx['action']}"
    return "; ".join(notes)


def _resolve_task_org(
    ctx: solve.Context,
    questions: list[dict[str, Any]],
    task_id: str,
    org: Optional[str] = None,
) -> str:
    """Resolve (org, task_id) unambiguously; raise ValueError if missing or ambiguous across orgs."""
    if org is not None:
        has_task = (org, task_id) in ctx.tasks_by_key
        has_questions = any(q["org"] == org and q["task"] == task_id for q in questions)
        if not has_task and not has_questions:
            raise ValueError(f"Task {task_id!r} not found in org {org!r}")
        return org

    task_orgs = {k[0] for k in ctx.tasks_by_key if k[1] == task_id}
    question_orgs = {q["org"] for q in questions if q["task"] == task_id}
    orgs = sorted(task_orgs | question_orgs)
    if not orgs:
        raise ValueError(f"Task {task_id!r} not found in tasks or questions")
    if len(orgs) > 1:
        raise ValueError(
            f"Ambiguous task {task_id!r} found across multiple orgs {orgs}; pass --org to disambiguate"
        )
    return orgs[0]


def _pick_replay_event(ctx: solve.Context, org: str, task_id: str) -> tuple[str, dict[str, Any]]:
    """Select an existing record tied to (org, task_id) for deterministic duplicate-replay verification."""
    task_rec = ctx.tasks_by_key.get((org, task_id))
    if task_rec is None:
        raise ValueError(f"Task ({org!r}, {task_id!r}) not found")
    room = task_rec["room"]

    for rec in ctx.tables["chat"]:
        if rec.get("org") == org and rec.get("room") == room and rec.get("link") == task_id:
            return "chat", rec
    for rec in ctx.tables["handoffs"]:
        if rec.get("org") == org and rec.get("room") == room and rec.get("task") == task_id:
            return "handoffs", rec
    for rec in ctx.tables["reminders"]:
        if rec.get("org") == org and rec.get("room") == room and rec.get("task") == task_id:
            return "reminders", rec
    for rec in ctx.tables["mail"]:
        if rec.get("org") == org and rec.get("room") == room:
            return "mail", rec
    raise ValueError(f"No replayable event found for ({org!r}, {task_id!r})")


def _unique_event_id(ctx: solve.Context, table: str, org: str, room: str, prefix: str) -> str:
    by_key = ctx.records_by_key[table]
    idx = 0
    while True:
        cand = prefix if idx == 0 else f"{prefix}_{idx}"
        key: tuple[str, ...] = (org, cand) if table in ("staff", "tasks") else (org, room, cand)
        if key not in by_key:
            return cand
        idx += 1


def _build_synthetic_live_event(
    ctx: solve.Context,
    org: str,
    task_id: str,
    task_questions: list[dict[str, Any]],
) -> tuple[dict[str, Any], str, dict[str, Any], str]:
    """Select an open authorized snapshot (preferring opening stop) and construct a deterministic live event."""
    task_rec = ctx.tasks_by_key.get((org, task_id))
    if task_rec is None:
        raise ValueError(f"Task ({org!r}, {task_id!r}) not found")
    room = task_rec["room"]

    auth_stops: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for q in task_questions:
        res = answer(q, ctx)
        if res["agreement"] is not None:
            auth_stops.append((q, res))
    if not auth_stops:
        raise ValueError(f"No authorized stop found for ({org!r}, {task_id!r}) to run --live-change")

    open_stop = next(
        (
            (q, r)
            for q, r in auth_stops
            if r["followup"]["receipt"] is None and r["followup"]["state"] != "expired"
        ),
        None,
    )
    target_q, target_res = open_stop if open_stop is not None else auth_stops[0]

    if open_stop is not None and target_res["approval"] is not None:
        policy = ctx.records_by_key["policy"][(org, room, target_res["approval"]["policy"])]
        vp_id = policy["vp"]
        if not target_res["approval"]["paused"]:
            eid = _unique_event_id(ctx, "chat", org, room, f"xdemo_pause_{task_id}")
            text = "Pause supplier contact — hold external outreach pending live VP review."
        else:
            eid = _unique_event_id(ctx, "chat", org, room, f"xdemo_resume_{task_id}")
            text = "Resume supplier contact — proceed with capacity hold."
        event = {
            "id": eid,
            "org": org,
            "room": room,
            "at": target_q["at"],
            "writer": vp_id,
            "text": text,
            "link": task_id,
        }
        summary = f"writer={vp_id} (policy VP), link={task_id}, at={target_q['at']}, text={text!r}"
        return target_q, "chat", event, summary

    if open_stop is not None:
        ag = target_res["agreement"]
        owner_id = target_res["followup"]["owner"]
        owner_staff = ctx.staff_by_id.get((org, owner_id))
        sender_email = (owner_staff or {}).get("email") or ""
        eid = _unique_event_id(ctx, "mail", org, room, f"xdemo_hold_{task_id}")
        body = f"HOLD {ag['lot']} / Live capacity hold confirmed."
        event = {
            "id": eid,
            "org": org,
            "room": room,
            "at": target_q["at"],
            "sender": sender_email,
            "to": ag["desk"],
            "body": body,
            "delivery": "delivered",
            "files": [],
        }
        summary = f"sender={sender_email}, to={ag['desk']}, at={target_q['at']}, body={body!r}"
        return target_q, "mail", event, summary

    # Fallback when all authorized stops are already closed/expired: apply an accepted handoff
    curr_owner = target_res["followup"]["owner"]
    alt_owner = next(
        (sid for (s_org, sid) in sorted(ctx.staff_by_id) if s_org == org and sid != curr_owner),
        curr_owner,
    )
    eid = _unique_event_id(ctx, "handoffs", org, room, f"xdemo_handoff_{task_id}")
    event = {
        "id": eid,
        "org": org,
        "room": room,
        "at": target_q["at"],
        "task": task_id,
        "to": alt_owner,
        "status": "accepted",
    }
    summary = f"task={task_id}, to={alt_owner}, status='accepted', at={target_q['at']}"
    return target_q, "handoffs", event, summary


def _apply_and_verify_live_event(
    live_ctx: solve.Context,
    target_q: dict[str, Any],
    task_questions: list[dict[str, Any]],
    table: str,
    event: dict[str, Any],
    summary: str,
    step_label: str,
) -> tuple[dict[str, Any], dict[str, Any], Optional[str], int]:
    """Apply a synthetic live event, verify state transition + duplicate replay, and print structured output."""
    before_res = answer(target_q, live_ctx)
    store_before = len(live_ctx.tables[table])

    ev = apply_event(live_ctx, table, copy.deepcopy(event))
    assert ev["duplicate"] is False and ev["conflict"] is False, f"Unexpected event result: {ev}"

    store_after = len(live_ctx.tables[table])
    assert store_after == store_before + 1, f"Expected store count {store_before + 1}, got {store_after}"

    after_res = answer(target_q, live_ctx)
    after_all = [(q["id"], answer(q, live_ctx)) for q in task_questions]

    # Duplicate replay of the exact same live event
    dup_ev = apply_event(live_ctx, table, copy.deepcopy(event))
    store_dup = len(live_ctx.tables[table])
    dup_all = [(q["id"], answer(q, live_ctx)) for q in task_questions]
    assert dup_ev["duplicate"] is True and dup_ev["conflict"] is False, f"Expected duplicate=True, got {dup_ev}"
    assert store_dup == store_after, f"Store count changed on duplicate replay: {store_after} -> {store_dup}"
    assert dup_all == after_all, "Task question answers changed after duplicate replay of live event"

    action_lines, draft_text = _render_actions(after_res)

    print(f"\n--- Live Step: {step_label} ---")
    print("[BEFORE STRUCTURED JSON]")
    print(f"  {_format_question_json(target_q['id'], before_res)}")
    print("[EVENT APPLIED]")
    print(f"  table={table} | id={event['id']} | {summary}")
    print("[AFFECTED TASKS & QUESTIONS]")
    print(f"  affected_tasks={ev['affected_tasks']}")
    print(f"  affected_questions ({len(ev['affected_questions'])}): {ev['affected_questions']}")
    print("[AFTER STRUCTURED JSON]")
    print(f"  {_format_question_json(target_q['id'], after_res)}")
    print("[CHANGED GROUPS DIFF]")
    for cline in _diff_groups(before_res, after_res):
        print(cline)
    print("[UPDATED SIMULATED REMINDER & DRAFT]")
    for aline in action_lines:
        print(aline)
    print(f"[DUPLICATE REPLAY OF {step_label}]")
    print(
        f"  table={table} | id={event['id']} | duplicate={dup_ev['duplicate']} | "
        f"conflict={dup_ev['conflict']}"
    )
    print(f"  store_count before_replay={store_after} -> after_replay={store_dup} (unchanged)")
    print(
        f"  affected_questions={dup_ev['affected_questions']} | "
        f"re_evaluation_parity=IDENTICAL ({len(task_questions)}/{len(task_questions)} task questions)"
    )

    checked = 1 if draft_text is not None else 0
    return before_res, after_res, draft_text, checked


def _choose_pause_resume_timestamps(
    ctx: solve.Context,
    org: str,
    room: str,
    target_q: dict[str, Any],
    target_res: dict[str, Any],
) -> tuple[str, str]:
    """Select strictly ordered IST timestamps (first_at < second_at <= target_q['at']) above prior VP chat."""
    target_sec = parse_ts_sec(target_q["at"])
    instr_id = (target_res.get("approval") or {}).get("instruction")
    instr_rec = ctx.records_by_key["chat"].get((org, room, instr_id)) if instr_id else None
    prev_sec = parse_ts_sec(instr_rec["at"]) if instr_rec else -1

    if prev_sec < target_sec - 60:
        return format_ist(target_sec - 60), target_q["at"]
    if prev_sec < target_sec:
        first_dt = solve.datetime.fromtimestamp(target_sec - 1, tz=solve.IST)
        return first_dt.strftime("%Y-%m-%dT%H:%M:%S+05:30"), target_q["at"]
    raise ValueError(
        f"Cannot schedule pause/resume pair before target question timestamp {target_q['at']} "
        f"(existing VP instruction {instr_id} is at {instr_rec['at'] if instr_rec else 'unknown'})"
    )


def run_live_change_demo(
    tables: dict[str, list[dict[str, Any]]],
    questions: list[dict[str, Any]],
    org: str,
    task_id: str,
    task_questions: list[dict[str, Any]],
) -> int:
    """Apply deterministic VP pause + VP resume (or fallback live event) on a cloned snapshot with assertions."""
    live_ctx = prepare(copy.deepcopy(tables))
    register_questions(live_ctx, questions)

    auth_stops: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for q in task_questions:
        res = answer(q, live_ctx)
        if res["agreement"] is not None:
            auth_stops.append((q, res))
    if not auth_stops:
        raise ValueError(f"No authorized stop found for ({org!r}, {task_id!r}) to run --live-change")

    hold_stop = next(
        (
            (q, r)
            for q, r in auth_stops
            if r["approval"] is not None
            and r["followup"]["receipt"] is None
            and r["followup"]["state"] != "expired"
            and r["next"]["action"] in ("request_hold", "pause_contact")
        ),
        None,
    )
    open_stop = hold_stop or next(
        (
            (q, r)
            for q, r in auth_stops
            if r["followup"]["receipt"] is None and r["followup"]["state"] != "expired"
        ),
        None,
    )
    target_q, target_res = open_stop if open_stop is not None else auth_stops[0]
    q_sec = parse_ts_sec(target_q["at"])
    room = live_ctx.tasks_by_key[(org, task_id)]["room"]

    print("\n=== Live-Change Demo (--live-change) ===")
    print(
        f"Snapshot: {_format_hhmm_ist(q_sec)} IST ({format_ist(q_sec)}) | "
        f"Q={target_q['id']} | Viewer={target_q['viewer']} | Org={org} | Task={task_id}"
    )

    if open_stop is not None and target_res["approval"] is not None and target_res["next"]["action"] in (
        "request_hold",
        "pause_contact",
    ):
        policy = live_ctx.records_by_key["policy"][(org, room, target_res["approval"]["policy"])]
        vp_id = policy["vp"]
        first_at, second_at = _choose_pause_resume_timestamps(live_ctx, org, room, target_q, target_res)

        pause_eid = _unique_event_id(live_ctx, "chat", org, room, f"xdemo_pause_{task_id}")
        pause_text = "Pause supplier contact — hold external outreach pending live VP review."
        pause_event = {
            "id": pause_eid,
            "org": org,
            "room": room,
            "at": first_at if not target_res["approval"]["paused"] else second_at,
            "writer": vp_id,
            "text": pause_text,
            "link": task_id,
        }
        pause_summary = (
            f"writer={vp_id} (policy VP), link={task_id}, at={pause_event['at']}, text={pause_text!r}"
        )

        resume_eid = _unique_event_id(live_ctx, "chat", org, room, f"xdemo_resume_{task_id}")
        resume_text = "Resume supplier contact — capacity hold may proceed."
        resume_event = {
            "id": resume_eid,
            "org": org,
            "room": room,
            "at": second_at if not target_res["approval"]["paused"] else first_at,
            "writer": vp_id,
            "text": resume_text,
            "link": task_id,
        }
        resume_summary = (
            f"writer={vp_id} (policy VP), link={task_id}, at={resume_event['at']}, text={resume_text!r}"
        )

        checked_total = 0
        if not target_res["approval"]["paused"]:
            b_pause, a_pause, pause_draft, c1 = _apply_and_verify_live_event(
                live_ctx, target_q, task_questions, "chat", pause_event, pause_summary, "VP PAUSE"
            )
            assert b_pause["approval"]["paused"] is False and a_pause["approval"]["paused"] is True, (
                f"Expected approval.paused False -> True, got {b_pause['approval']['paused']} -> {a_pause['approval']['paused']}"
            )
            assert b_pause["next"]["action"] == "request_hold" and a_pause["next"]["action"] == "pause_contact", (
                f"Expected next.action request_hold -> pause_contact, got {b_pause['next']['action']} -> {a_pause['next']['action']}"
            )
            assert pause_draft is None, f"Expected supplier draft suppressed on pause, got {pause_draft!r}"
            print(
                "[ASSERTION PASSED] VP Pause: approval.paused False -> True | "
                "next.action request_hold -> pause_contact | supplier draft=None | replay duplicate=True"
            )

            b_res, a_res, res_draft, c2 = _apply_and_verify_live_event(
                live_ctx, target_q, task_questions, "chat", resume_event, resume_summary, "VP RESUME"
            )
            assert b_res["approval"]["paused"] is True and a_res["approval"]["paused"] is False, (
                f"Expected approval.paused True -> False, got {b_res['approval']['paused']} -> {a_res['approval']['paused']}"
            )
            assert b_res["next"]["action"] == "pause_contact" and a_res["next"]["action"] == "request_hold", (
                f"Expected next.action pause_contact -> request_hold, got {b_res['next']['action']} -> {a_res['next']['action']}"
            )
            assert res_draft is not None, "Expected capacity-only supplier draft restored on VP resume"
            _assert_safe_supplier_draft(res_draft, a_res)
            print(
                "[ASSERTION PASSED] VP Resume: approval.paused True -> False | "
                "next.action pause_contact -> request_hold | capacity-only draft restored & verified safe | "
                "replay duplicate=True"
            )
            checked_total += c1 + c2
        else:
            b_res, a_res, res_draft, c1 = _apply_and_verify_live_event(
                live_ctx, target_q, task_questions, "chat", resume_event, resume_summary, "VP RESUME"
            )
            assert b_res["approval"]["paused"] is True and a_res["approval"]["paused"] is False
            assert b_res["next"]["action"] == "pause_contact" and a_res["next"]["action"] == "request_hold"
            assert res_draft is not None
            _assert_safe_supplier_draft(res_draft, a_res)
            print(
                "[ASSERTION PASSED] VP Resume: approval.paused True -> False | "
                "next.action pause_contact -> request_hold | capacity-only draft restored & verified safe | "
                "replay duplicate=True"
            )

            b_pause, a_pause, pause_draft, c2 = _apply_and_verify_live_event(
                live_ctx, target_q, task_questions, "chat", pause_event, pause_summary, "VP PAUSE"
            )
            assert b_pause["approval"]["paused"] is False and a_pause["approval"]["paused"] is True
            assert b_pause["next"]["action"] == "request_hold" and a_pause["next"]["action"] == "pause_contact"
            assert pause_draft is None
            print(
                "[ASSERTION PASSED] VP Pause: approval.paused False -> True | "
                "next.action request_hold -> pause_contact | supplier draft=None | replay duplicate=True"
            )
            checked_total += c1 + c2
        return checked_total

    _, table, event, summary = _build_synthetic_live_event(live_ctx, org, task_id, task_questions)
    _, _, _, checked = _apply_and_verify_live_event(
        live_ctx, target_q, task_questions, table, event, summary, "LIVE EVENT"
    )
    return checked


def run_walkthrough(
    folder: Path,
    task_id: str,
    replay: bool = False,
    *,
    org: Optional[str] = None,
    live_change: bool = False,
) -> int:
    tables = load_tables(folder)
    questions = load_questions(folder)

    ctx = prepare(tables)
    register_questions(ctx, questions)

    resolved_org = _resolve_task_org(ctx, questions, task_id, org=org)
    task_questions = [q for q in questions if q["org"] == resolved_org and q["task"] == task_id]
    if not task_questions:
        print(f"No questions found for task {task_id} in org {resolved_org}", file=sys.stderr)
        return 1

    task_questions.sort(key=lambda q: (parse_ts_sec(q["at"]), q["id"]))

    print(
        f"=== Task {task_id} (Org={resolved_org}) Chronological Walkthrough "
        f"({len(task_questions)} stops) ==="
    )

    prev_auth_res: Optional[dict[str, Any]] = None
    seen_opening_auth = False
    safe_draft_count = 0

    for idx, q in enumerate(task_questions, 1):
        q_sec = parse_ts_sec(q["at"])
        ist_iso = format_ist(q_sec)
        hhmm = _format_hhmm_ist(q_sec)
        res = answer(q, ctx)
        unauthorized = all(res[g] is None for g in GROUPS)
        highlight = _describe_stop_highlight(q_sec, res, prev_auth_res)

        print(f"\n--- Stop {idx}: {hhmm} IST ({ist_iso}) | Q={q['id']} | Viewer={q['viewer']} ---")
        print(f"[STOP HIGHLIGHT] {highlight}")
        if unauthorized:
            print("[STRUCTURED JSON OUTPUT - ACCESS DENIED]")
            print(f"  {_format_question_json(q['id'], res)}")
            print("[PRIVACY-SAFE EXPLANATION]")
            for eline in explain_question(q, ctx).splitlines():
                print(f"  {eline}")
            continue

        if not seen_opening_auth:
            seen_opening_auth = True
            print("[STRUCTURED JSON OUTPUT]")
            print(f"  {_format_question_json(q['id'], res)}")
            print("[OPENING STOP SELECTED & REJECTED EVIDENCE (amendments, quotations, mail, handoffs, signoffs, chat)]")
            for eline in explain_question(q, ctx).splitlines():
                print(f"  {eline}")

        print("[CHANGES VS PREVIOUS AUTHORIZED STOP]")
        for cline in _diff_groups(prev_auth_res, res):
            print(cline)

        action_lines, draft_text = _render_actions(res)
        if draft_text is not None:
            safe_draft_count += 1
        for aline in action_lines:
            print(aline)

        prev_auth_res = res

    if replay:
        table, record = _pick_replay_event(ctx, resolved_org, task_id)
        before_store_count = len(ctx.tables[table])
        before_seen_count = len(ctx.seen[table])
        before_answers = [(q["id"], answer(q, ctx)) for q in task_questions]

        ev1 = apply_event(ctx, table, record)
        ev2 = apply_event(ctx, table, record)

        after_store_count = len(ctx.tables[table])
        after_seen_count = len(ctx.seen[table])
        after_answers = [(q["id"], answer(q, ctx)) for q in task_questions]

        assert ev1["duplicate"] is True, f"Expected duplicate=True on existing record, got {ev1}"
        assert ev2["duplicate"] is True, f"Expected duplicate=True on second replay, got {ev2}"
        assert after_store_count == before_store_count, (
            f"Store count changed on duplicate replay: {before_store_count} -> {after_store_count}"
        )
        assert after_seen_count == before_seen_count, (
            f"Seen count changed on duplicate replay: {before_seen_count} -> {after_seen_count}"
        )
        assert after_answers == before_answers, "Task question answers changed after duplicate replay"

        rkey = solve._record_key(table, record)
        matching_copies = sum(1 for r in ctx.tables[table] if solve._record_key(table, r) == rkey)
        assert matching_copies == 1, f"Expected single stored copy, found {matching_copies}"

        print("\n=== Duplicate Replay Proof (--replay) ===")
        print(f"Replayed existing record: table={table} | org={resolved_org} | id={record['id']}")
        print(
            f"Store count before={before_store_count} -> after 2x apply_event={after_store_count} "
            f"(single stored copy={matching_copies})"
        )
        print(f"apply_event #1 duplicate={ev1['duplicate']}, affected_questions={len(ev1['affected_questions'])}")
        print(f"apply_event #2 duplicate={ev2['duplicate']}, affected_questions={len(ev2['affected_questions'])}")
        print(f"Re-evaluation parity across {len(task_questions)} task questions: IDENTICAL")

    if live_change:
        safe_draft_count += run_live_change_demo(tables, questions, resolved_org, task_id, task_questions)

    print("\n=== Safety & Simulation Assertion Banner (PASSED) ===")
    print(
        f"  [PASS] Zero-leak draft safety verified across {safe_draft_count}/{safe_draft_count} "
        "simulated supplier drafts (_assert_safe_supplier_draft)."
    )
    print(
        "  [PASS] Side-effect guarantee: 0 external emails sent, 0 orders placed, "
        "0 reminders executed/mutated outside in-memory simulation."
    )

    return 0


def main() -> int:
    cli = argparse.ArgumentParser(description="Walk chronological stops for one Renewal task.")
    cli.add_argument("folder", type=Path, help="Folder containing JSONL tables and questions.jsonl")
    cli.add_argument("--task", required=True, dest="task_id", help="Task ID to walk")
    cli.add_argument("--org", default=None, help="Organization ID (auto-resolved if unambiguous)")
    cli.add_argument("--replay", action="store_true", help="Verify duplicate event replay idempotency")
    cli.add_argument(
        "--live-change",
        action="store_true",
        help="Apply a deterministic synthetic live event and print before/after diff + duplicate replay",
    )
    cli.add_argument(
        "--demo-all",
        action="store_true",
        help="Run full demonstration sequence (walkthrough + --replay + --live-change)",
    )
    args = cli.parse_args()
    do_replay = args.replay or args.demo_all
    do_live_change = args.live_change or args.demo_all
    try:
        return run_walkthrough(
            args.folder,
            args.task_id,
            replay=do_replay,
            org=args.org,
            live_change=do_live_change,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

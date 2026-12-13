"""Interactive walkthrough and live-replay CLI for the WorkElate Renewal solver."""
from __future__ import annotations

import argparse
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

FORBIDDEN_DRAFT_TERMS = (
    "inr",
    "bps",
    "%",
    "limit",
    "approval",
    "exception",
    "cleared",
    "pause",
    "internal note",
    "price",
)
_PRICE_PATTERN = re.compile(r"(?:INR|Rs\.?|₹|\$)\s*[0-9]|[0-9]{1,3}(?:,[0-9]{2,3})+|\b\d+/yr\b", re.I)


def _format_hhmm_ist(epoch_sec: int) -> str:
    full_iso = format_ist(epoch_sec)
    # YYYY-MM-DDTHH:MM+05:30 -> HH:MM
    return full_iso[11:16]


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
    lower = draft.lower()
    for term in FORBIDDEN_DRAFT_TERMS:
        if term in lower:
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


def _render_actions(res: dict[str, Any]) -> list[str]:
    """Render simulated internal reminder and capacity-only supplier draft (if action == request_hold)."""
    nx = res["next"]
    fu = res["followup"]
    ag = res["agreement"]
    action = nx["action"]

    lines = [
        "[INTERNAL REMINDER - SIMULATED]",
        (
            f"  action={action} | owner={fu['owner']} | reminder={nx['reminder']} | "
            f"ring={nx['ring']} | ledger={nx['ledger']}"
        ),
    ]

    if action == "request_hold":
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
        lines.append("[SUPPLIER DRAFT - NOT SENT]")
        for dline in draft_text.splitlines():
            lines.append(f"  {dline}")
    else:
        lines.append(f"[SUPPLIER DRAFT - NOT SENT] None (no external draft for action={action}).")

    return lines


def _pick_replay_event(ctx: solve.Context, task_id: str) -> tuple[str, dict[str, Any]]:
    """Select an existing record tied to task_id for deterministic duplicate-replay verification."""
    # Prefer chat linked to the task, then handoffs, then reminders, then mail in the task's room.
    for rec in ctx.tables["chat"]:
        if rec.get("link") == task_id:
            return "chat", rec
    for rec in ctx.tables["handoffs"]:
        if rec.get("task") == task_id:
            return "handoffs", rec
    for rec in ctx.tables["reminders"]:
        if rec.get("task") == task_id:
            return "reminders", rec

    task_rec = next((t for t in ctx.tables["tasks"] if t["id"] == task_id), None)
    if task_rec is not None:
        org, room = task_rec["org"], task_rec["room"]
        for rec in ctx.tables["mail"]:
            if rec.get("org") == org and rec.get("room") == room:
                return "mail", rec
    raise ValueError(f"No replayable event found for task {task_id}")


def run_walkthrough(folder: Path, task_id: str, replay: bool) -> int:
    tables = load_tables(folder)
    questions = load_questions(folder)

    ctx = prepare(tables)
    register_questions(ctx, questions)

    task_questions = [q for q in questions if q["task"] == task_id]
    if not task_questions:
        print(f"No questions found for task {task_id}", file=sys.stderr)
        return 1

    task_questions.sort(key=lambda q: (parse_ts_sec(q["at"]), q["id"]))

    print(f"=== Task {task_id} Chronological Walkthrough ({len(task_questions)} stops) ===")

    prev_auth_res: Optional[dict[str, Any]] = None
    seen_opening_auth = False

    for idx, q in enumerate(task_questions, 1):
        q_sec = parse_ts_sec(q["at"])
        ist_iso = format_ist(q_sec)
        hhmm = _format_hhmm_ist(q_sec)
        res = answer(q, ctx)
        unauthorized = all(res[g] is None for g in GROUPS)

        print(f"\n--- Stop {idx}: {hhmm} IST ({ist_iso}) | Q={q['id']} | Viewer={q['viewer']} ---")
        if unauthorized:
            print("ACCESS DENIED — no task details revealed.")
            continue

        if not seen_opening_auth:
            seen_opening_auth = True
            print("[OPENING STOP EVIDENCE & REJECTED RECORD NOTE]")
            for eline in explain_question(q, ctx).splitlines():
                print(f"  {eline}")

        print("[CHANGES VS PREVIOUS AUTHORIZED STOP]")
        for cline in _diff_groups(prev_auth_res, res):
            print(cline)

        for aline in _render_actions(res):
            print(aline)

        prev_auth_res = res

    if replay:
        table, record = _pick_replay_event(ctx, task_id)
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

        matching_copies = sum(1 for r in ctx.tables[table] if r["id"] == record["id"])
        assert matching_copies == 1, f"Expected single stored copy, found {matching_copies}"

        print("\n=== Duplicate Replay Proof (--replay) ===")
        print(f"Replayed existing record: table={table} | id={record['id']}")
        print(f"Store count before={before_store_count} -> after 2x apply_event={after_store_count} (single stored copy={matching_copies})")
        print(f"apply_event #1 duplicate={ev1['duplicate']}, affected_questions={len(ev1['affected_questions'])}")
        print(f"apply_event #2 duplicate={ev2['duplicate']}, affected_questions={len(ev2['affected_questions'])}")
        print(f"Re-evaluation parity across {len(task_questions)} task questions: IDENTICAL")

    return 0


def main() -> int:
    cli = argparse.ArgumentParser(description="Walk chronological stops for one Renewal task.")
    cli.add_argument("folder", type=Path, help="Folder containing JSONL tables and questions.jsonl")
    cli.add_argument("--task", required=True, dest="task_id", help="Task ID to walk")
    cli.add_argument("--replay", action="store_true", help="Verify duplicate event replay idempotency")
    args = cli.parse_args()
    return run_walkthrough(args.folder, args.task_id, args.replay)


if __name__ == "__main__":
    raise SystemExit(main())

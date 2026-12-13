"""Pure-Python adapter bridging the Renewal solver/agent engines to the optional UI.

Zero Streamlit imports and zero duplicated procurement business rules.
All domain evaluations, diffs, supplier-draft safety checks, and incremental
mutations delegate directly to ``solve`` and ``agent``.
"""
from __future__ import annotations

import bisect
import copy
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Optional, Union

RENEWAL_DIR = Path(__file__).resolve().parent.parent
if str(RENEWAL_DIR) not in sys.path:
    sys.path.insert(0, str(RENEWAL_DIR))

import agent  # noqa: E402
import solve  # noqa: E402

DEFAULT_DATASET = "1000"
DEFAULT_ORG = "TW"
DEFAULT_QUESTION_BY_DATASET: dict[str, str] = {
    "1000": "x29e267e6f08b",
    "10000": "x3f117b2f2c07",
}
QUESTION_DEFAULT_VIEWER = "__question_default__"

DATASET_PATHS: dict[str, Path] = {
    "1000": RENEWAL_DIR / "data" / "1000" / "renewal",
    "10000": RENEWAL_DIR / "data" / "10000" / "renewal",
}
RESULTS_DIR = RENEWAL_DIR / "results"
BENCHMARK_FILENAMES: dict[str, str] = {
    "1000": "benchmark_1000.json",
    "10000": "benchmark_10000.json",
    "incremental": "incremental_benchmark.json",
    "environment": "benchmark_environment.json",
}
PROTECTED_SESSION_KEYS: tuple[str, ...] = (
    "selected_evidence",
    "active_draft",
    "live_events",
    "live_diff",
    "raw_json_payload",
    "last_live_result",
)


def load_raw_dataset(
    dataset_key: str,
    custom_folder: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    """Load immutable raw JSONL tables and questions without reading checks.jsonl."""
    if custom_folder is not None and str(custom_folder).strip():
        folder = Path(custom_folder).expanduser().resolve()
        resolved_key = "custom"
    else:
        if dataset_key not in DATASET_PATHS:
            raise ValueError(f"Unknown dataset key: {dataset_key!r}")
        folder = DATASET_PATHS[dataset_key]
        resolved_key = dataset_key

    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"Dataset folder not found: {folder}")

    loaded_tables = solve.load_tables(folder)
    loaded_questions = solve.load_questions(folder)
    tables: dict[str, list[dict[str, Any]]] = {
        name: list(loaded_tables.get(name, ())) for name in solve.TABLES
    }
    questions: list[dict[str, Any]] = list(loaded_questions)
    record_counts = {name: len(tables[name]) for name in solve.TABLES}
    return {
        "dataset_key": resolved_key,
        "folder": str(folder),
        "tables": tables,
        "questions": questions,
        "record_counts": record_counts,
        "question_count": len(questions),
    }


def load_benchmark_artifacts(
    results_dir: Optional[Union[str, Path]] = None,
) -> dict[str, Optional[dict[str, Any]]]:
    """Load pre-generated benchmark JSON artifacts; return None for missing/corrupt files."""
    base = Path(results_dir) if results_dir is not None else RESULTS_DIR
    artifacts: dict[str, Optional[dict[str, Any]]] = {}
    for key, filename in BENCHMARK_FILENAMES.items():
        path = base / filename
        try:
            if not path.is_file():
                artifacts[key] = None
                continue
            parsed = json.loads(path.read_text(encoding="utf-8"))
            artifacts[key] = parsed if isinstance(parsed, dict) else None
        except Exception:
            artifacts[key] = None
    return artifacts


def load_checker_transcript(
    name: str,
    results_dir: Optional[Union[str, Path]] = None,
) -> Optional[str]:
    """Load checker verification text file gracefully; return None if unavailable."""
    base = Path(results_dir) if results_dir is not None else RESULTS_DIR
    safe_name = Path(name).name
    if not safe_name:
        return None
    path = base / safe_name
    try:
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8").strip()
        return text if text else None
    except Exception:
        return None


def safe_metric_str(val: Any, suffix: str = "", fmt: Optional[str] = None) -> str:
    """Format numeric or scalar metrics safely, returning 'Not available' when absent."""
    if val is None:
        return "Not available"
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return "Not available"
    try:
        if fmt:
            formatted = fmt.format(val) if "{" in fmt else format(val, fmt)
        else:
            formatted = str(val)
    except (ValueError, TypeError):
        return "Not available"
    return f"{formatted}{suffix}"


def create_session_context(
    tables: dict[str, list[dict[str, Any]]],
    questions: list[dict[str, Any]],
) -> solve.Context:
    """Build an isolated per-session Context from deep-copied raw tables and questions."""
    tables_copy = copy.deepcopy(tables)
    questions_copy = copy.deepcopy(questions)
    ctx = solve.prepare(tables_copy)
    solve.register_questions(ctx, questions_copy)
    return ctx


def is_authorized_answer(res: Optional[dict[str, Any]]) -> bool:
    """Return True iff the solver returned an authorized non-null decision payload."""
    if not isinstance(res, dict):
        return False
    if res.get("agreement") is None:
        return False
    return not all(res.get(group) is None for group in solve.GROUPS)


def apply_viewer_override(
    q: dict[str, Any],
    viewer_override: Optional[str],
) -> dict[str, Any]:
    """Return a shallow question copy with viewer replaced when an override is active."""
    eff_q = dict(q)
    if viewer_override and viewer_override != QUESTION_DEFAULT_VIEWER:
        eff_q["viewer"] = viewer_override
    return eff_q


def clear_protected_session_state(session_state: Any) -> None:
    """Remove all protected decision, evidence, draft, and diff keys from session state."""
    for key in PROTECTED_SESSION_KEYS:
        if hasattr(session_state, "pop"):
            session_state.pop(key, None)
        elif key in session_state:
            del session_state[key]


def verify_supplier_draft_safety(
    draft: Optional[str],
    res: Optional[dict[str, Any]],
) -> tuple[bool, str]:
    """Validate draft using agent._assert_safe_supplier_draft without throwing on checks."""
    if not is_authorized_answer(res):
        return True, "Unauthorized — no draft generated"
    if draft is None:
        action = ((res or {}).get("next") or {}).get("action")
        return True, f"No external supplier draft emitted for action={action}."
    try:
        agent._assert_safe_supplier_draft(draft, res or {})
    except AssertionError as exc:
        return False, str(exc)
    return True, "Verified capacity-only draft (zero price, bps, limit, approval, or internal terms)"


def build_safe_supplier_draft(res: Optional[dict[str, Any]]) -> Optional[str]:
    """Build capacity-only supplier draft guarded against unauthorized/null payloads."""
    if res is None or res.get("agreement") is None or res.get("next") is None:
        return None
    return agent._build_supplier_draft(res)


def list_orgs(ctx: solve.Context) -> list[str]:
    """List organizations with tasks or questions, prioritizing DEFAULT_ORG first."""
    orgs = sorted(
        set(ctx.tasks_by_org.keys()) | {org for (org, _) in ctx.questions_by_task.keys()}
    )
    if DEFAULT_ORG in orgs:
        orgs.remove(DEFAULT_ORG)
        orgs.insert(0, DEFAULT_ORG)
    return orgs


def list_viewers_for_org(
    ctx: solve.Context,
    questions: list[dict[str, Any]],
    org: str,
) -> list[dict[str, str]]:
    """Return deterministic viewer selector options referenced by org questions or access rules."""
    viewer_ids: set[str] = set()
    for q in questions:
        if q.get("org") == org and q.get("viewer"):
            viewer_ids.add(q["viewer"])
    for acc in ctx.tables.get("access", ()):
        if acc.get("org") == org and acc.get("viewer"):
            viewer_ids.add(acc["viewer"])

    options: list[dict[str, str]] = []
    for vid in sorted(viewer_ids):
        staff = ctx.staff_by_id.get((org, vid))
        name = staff.get("name") if staff else vid
        role = staff.get("role") if staff else "unknown"
        options.append(
            {
                "id": vid,
                "name": str(name),
                "role": str(role),
                "label": f"{vid} · {name} ({role})",
            }
        )
    options.sort(key=lambda item: (0 if item["role"] == "lead" else 1, item["name"], item["id"]))
    return options


def get_task_questions(
    ctx: solve.Context,
    org: str,
    task_id: str,
) -> list[dict[str, Any]]:
    """Return chronologically sorted questions for (org, task_id)."""
    qs = list(ctx.questions_by_task.get((org, task_id), ()))
    qs.sort(key=lambda q: (solve.parse_ts_sec(q["at"]), q["id"]))
    return qs


def list_tasks_for_org(
    ctx: solve.Context,
    questions: list[dict[str, Any]],
    org: str,
    viewer_override: Optional[str] = None,
) -> list[dict[str, Any]]:
    """List org tasks with strict privacy redaction when the active viewer lacks a grant."""
    task_ids = list(
        dict.fromkeys(
            list(ctx.tasks_by_org.get(org, ()))
            + [q["task"] for q in questions if q.get("org") == org and q.get("task")]
        )
    )
    items: list[dict[str, Any]] = []
    for tid in task_ids:
        task_qs = get_task_questions(ctx, org, tid)
        any_auth = any(
            is_authorized_answer(solve.answer(apply_viewer_override(q, viewer_override), ctx))
            for q in task_qs
        )
        if any_auth:
            task_rec = ctx.tasks_by_key.get((org, tid), {})
            title = str(task_rec.get("title") or "Renewal Task")
            label = f"{tid} · {title}"
        else:
            title = None
            label = f"{tid} · Restricted (access denied)"
        items.append(
            {
                "task_id": tid,
                "authorized": any_auth,
                "label": label,
                "title": title,
                "question_count": len(task_qs),
            }
        )
    items.sort(key=lambda item: (0 if item["authorized"] else 1, item["task_id"]))
    return items


def resolve_default_selection(
    ctx: solve.Context,
    questions: list[dict[str, Any]],
    dataset_key: str,
) -> dict[str, str]:
    """Resolve default org, task, question, and viewer selection for a dataset."""
    orgs = list_orgs(ctx)
    target_qid = DEFAULT_QUESTION_BY_DATASET.get(dataset_key)
    if target_qid:
        match = next((q for q in questions if q.get("id") == target_qid), None)
        if match is not None:
            return {
                "org": match["org"],
                "task_id": match["task"],
                "question_id": match["id"],
                "viewer": QUESTION_DEFAULT_VIEWER,
            }

    for org in orgs:
        for q in questions:
            if q.get("org") == org and is_authorized_answer(solve.answer(q, ctx)):
                return {
                    "org": org,
                    "task_id": q["task"],
                    "question_id": q["id"],
                    "viewer": QUESTION_DEFAULT_VIEWER,
                }

    fallback_org = orgs[0] if orgs else DEFAULT_ORG
    fallback_q = next((q for q in questions if q.get("org") == fallback_org), None)
    if fallback_q is None and questions:
        fallback_q = questions[0]
    if fallback_q is not None:
        return {
            "org": fallback_q["org"],
            "task_id": fallback_q["task"],
            "question_id": fallback_q["id"],
            "viewer": QUESTION_DEFAULT_VIEWER,
        }
    return {
        "org": fallback_org,
        "task_id": "",
        "question_id": "",
        "viewer": QUESTION_DEFAULT_VIEWER,
    }


def evaluate_question(
    ctx: solve.Context,
    question: dict[str, Any],
    viewer_override: Optional[str] = None,
) -> dict[str, Any]:
    """Evaluate a single question cleanly with strict unauthorized metadata redaction."""
    eff_q = apply_viewer_override(question, viewer_override)
    res = solve.answer(eff_q, ctx)
    authorized = is_authorized_answer(res)
    explanation = solve.explain_question(eff_q, ctx)
    q_sec = solve.parse_ts_sec(eff_q["at"])
    at_ist = solve.format_ist(q_sec)
    json_payload = {"q": eff_q["id"], **{group: res[group] for group in solve.GROUPS}}
    viewer_label = solve._staff_label(ctx, eff_q["org"], eff_q["viewer"])

    if not authorized:
        return {
            "authorized": False,
            "question_id": eff_q["id"],
            "org": eff_q["org"],
            "task_id": None,
            "task_title": None,
            "task_summary": None,
            "room": None,
            "viewer": eff_q["viewer"],
            "viewer_label": viewer_label,
            "owner": None,
            "owner_label": None,
            "at": eff_q["at"],
            "at_ist": at_ist,
            "question_text": None,
            "answer": {group: None for group in solve.GROUPS},
            "json_payload": json_payload,
            "explanation": explanation,
            "supplier_draft": None,
            "draft_safe": True,
            "draft_safety_note": "Unauthorized — no draft generated",
        }

    org = eff_q["org"]
    task_id = eff_q["task"]
    task_rec = ctx.tasks_by_key[(org, task_id)]
    owner_id = res["followup"]["owner"]
    draft = build_safe_supplier_draft(res)
    draft_safe, draft_note = verify_supplier_draft_safety(draft, res)

    return {
        "authorized": True,
        "question_id": eff_q["id"],
        "org": org,
        "task_id": task_id,
        "task_title": task_rec.get("title"),
        "task_summary": task_rec.get("summary"),
        "room": task_rec.get("room"),
        "viewer": eff_q["viewer"],
        "viewer_label": viewer_label,
        "owner": owner_id,
        "owner_label": solve._staff_label(ctx, org, owner_id),
        "at": eff_q["at"],
        "at_ist": at_ist,
        "question_text": eff_q.get("text"),
        "answer": res,
        "json_payload": json_payload,
        "explanation": explanation,
        "supplier_draft": draft,
        "draft_safe": draft_safe,
        "draft_safety_note": draft_note,
    }


def compute_structured_group_diff(
    before_res: Optional[dict[str, Any]],
    after_res: Optional[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compute field-level diffs across solve.GROUPS; never diff unauthorized vs authorized."""
    if not is_authorized_answer(after_res):
        return []
    if before_res is None:
        rows: list[dict[str, Any]] = []
        for group in solve.GROUPS:
            val = (after_res or {}).get(group)
            if val is None:
                rows.append({"group": group, "field": "(group)", "before": None, "after": None})
            else:
                for key, fval in val.items():
                    rows.append({"group": group, "field": key, "before": None, "after": fval})
        return rows

    if not is_authorized_answer(before_res):
        return []

    diffs: list[dict[str, Any]] = []
    for group in solve.GROUPS:
        old_g = (before_res or {}).get(group)
        new_g = (after_res or {}).get(group)
        if old_g == new_g:
            continue
        if old_g is None or new_g is None:
            diffs.append({"group": group, "field": "(group)", "before": old_g, "after": new_g})
            continue
        keys = list(dict.fromkeys(list(old_g.keys()) + list(new_g.keys())))
        for key in keys:
            if old_g.get(key) != new_g.get(key):
                diffs.append(
                    {
                        "group": group,
                        "field": key,
                        "before": old_g.get(key),
                        "after": new_g.get(key),
                    }
                )
    return diffs


def build_task_timeline(
    ctx: solve.Context,
    org: str,
    task_id: str,
    viewer_override: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Build chronological task stops reusing agent._describe_stop_highlight and _diff_groups."""
    stops: list[dict[str, Any]] = []
    task_questions = get_task_questions(ctx, org, task_id)
    prev_auth_res: Optional[dict[str, Any]] = None

    for idx, q in enumerate(task_questions, 1):
        q_sec = solve.parse_ts_sec(q["at"])
        hhmm = agent._format_hhmm_ist(q_sec)
        eval_res = evaluate_question(ctx, q, viewer_override=viewer_override)
        highlight = agent._describe_stop_highlight(q_sec, eval_res["answer"], prev_auth_res)

        if eval_res["authorized"]:
            diff_summary = agent._diff_groups(prev_auth_res, eval_res["answer"])
            structured_diff = compute_structured_group_diff(prev_auth_res, eval_res["answer"])
            prev_auth_res = eval_res["answer"]
        else:
            diff_summary = ["  - (redacted: unauthorized stop)"]
            structured_diff = []

        stops.append(
            {
                "stop_index": idx,
                "question": q,
                "question_id": eval_res["question_id"],
                "at_sec": q_sec,
                "at_ist": eval_res["at_ist"],
                "hhmm_ist": hhmm,
                "viewer": eval_res["viewer"],
                "viewer_label": eval_res["viewer_label"],
                "authorized": eval_res["authorized"],
                "highlight": highlight,
                "eval": eval_res,
                "diff_summary": diff_summary,
                "structured_diff": structured_diff,
            }
        )
    return stops


def _categorize_rejected_lines(explanation: str) -> dict[str, list[str]]:
    """Parse rejected evidence lines from solve.explain_question into categories."""
    categories: dict[str, list[str]] = {
        "Agreements & Amendments": [],
        "Quotations": [],
        "Reservation Emails": [],
        "Handoffs": [],
        "Approval, Policy & Chat": [],
        "Other": [],
    }
    marker = "Rejected evidence (at <= question time):"
    if marker not in explanation:
        return categories

    after = explanation.split(marker, 1)[1]
    for raw_line in after.splitlines():
        stripped = raw_line.strip()
        if not stripped.startswith("- "):
            continue
        item = stripped[2:].strip()
        if item.startswith("Document ") or item.startswith("Amendment "):
            categories["Agreements & Amendments"].append(item)
        elif item.startswith("Quotation "):
            categories["Quotations"].append(item)
        elif item.startswith("Mail "):
            categories["Reservation Emails"].append(item)
        elif item.startswith("Handoff "):
            categories["Handoffs"].append(item)
        elif item.startswith("Signoff ") or item.startswith("Chat ") or item.startswith("Policy "):
            categories["Approval, Policy & Chat"].append(item)
        else:
            categories["Other"].append(item)
    return categories


def _room_records_up_to(
    ctx: solve.Context,
    table: str,
    org: str,
    room: str,
    q_sec: int,
) -> list[dict[str, Any]]:
    """Return strictly (org, room, at <= q_sec) records from indexed bucket."""
    bucket = ctx.by_room.get((table, org, room), [])
    end_idx = bisect.bisect_right(bucket, (q_sec, 1))
    return [copy.deepcopy(bucket[i][3]) for i in range(end_idx)]


def build_evidence_inspection(
    ctx: solve.Context,
    question: dict[str, Any],
    viewer_override: Optional[str] = None,
) -> dict[str, Any]:
    """Collect privacy-gated winning records, rejected traces, and room records at <= q_sec."""
    eval_res = evaluate_question(ctx, question, viewer_override=viewer_override)
    if not eval_res["authorized"]:
        return {
            "authorized": False,
            "question_id": eval_res["question_id"],
            "at_ist": eval_res["at_ist"],
            "viewer_label": eval_res["viewer_label"],
            "explanation": eval_res["explanation"],
            "winning": {},
            "rejected_by_category": {},
            "sections": {},
            "room_records": {},
        }

    eff_q = apply_viewer_override(question, viewer_override)
    org = eff_q["org"]
    task_id = eff_q["task"]
    room = ctx.tasks_by_key[(org, task_id)]["room"]
    q_sec = solve.parse_ts_sec(eff_q["at"])
    res = eval_res["answer"]

    ag = res["agreement"]
    pr = res["price"]
    ap = res["approval"]
    fu = res["followup"]
    nx = res["next"]

    winning: dict[str, Any] = {
        "agreement": copy.deepcopy(ctx.records_by_key["documents"].get((org, room, ag["source"]))),
        "riders": [
            copy.deepcopy(ctx.records_by_key["documents"].get((org, room, rid)))
            for rid in ag["riders"]
            if (org, room, rid) in ctx.records_by_key["documents"]
        ],
        "quotation": (
            copy.deepcopy(ctx.records_by_key["documents"].get((org, room, pr["quote"])))
            if pr and pr.get("quote")
            else None
        ),
        "supplier_mail": (
            copy.deepcopy(ctx.records_by_key["mail"].get((org, room, pr["letter"])))
            if pr and pr.get("letter")
            else None
        ),
        "policy": (
            copy.deepcopy(ctx.records_by_key["policy"].get((org, room, ap["policy"])))
            if ap and ap.get("policy")
            else None
        ),
        "vp_signoff": (
            copy.deepcopy(ctx.records_by_key["signoffs"].get((org, room, ap["vp"])))
            if ap and ap.get("vp")
            else None
        ),
        "finance_signoff": (
            copy.deepcopy(ctx.records_by_key["signoffs"].get((org, room, ap["finance"])))
            if ap and ap.get("finance")
            else None
        ),
        "vp_instruction": (
            copy.deepcopy(ctx.records_by_key["chat"].get((org, room, ap["instruction"])))
            if ap and ap.get("instruction")
            else None
        ),
        "handoff": (
            copy.deepcopy(ctx.records_by_key["handoffs"].get((org, room, fu["handoff"])))
            if fu.get("handoff")
            else None
        ),
        "receipt_mail": (
            copy.deepcopy(ctx.records_by_key["mail"].get((org, room, fu["receipt"])))
            if fu.get("receipt")
            else None
        ),
        "reminder_ledger": (
            copy.deepcopy(ctx.records_by_key["reminders"].get((org, room, nx["ledger"])))
            if nx.get("ledger")
            else None
        ),
    }

    room_records = {
        table: _room_records_up_to(ctx, table, org, room, q_sec)
        for table in ("documents", "mail", "policy", "signoffs", "chat", "handoffs", "reminders", "access")
    }

    docs = room_records["documents"]
    mails = room_records["mail"]
    desk = ag.get("desk", "")

    agreements_amendments = [
        d for d in docs if d.get("kind") in ("agreement", "amendment")
    ]
    quotations = [d for d in docs if d.get("kind") == "quotation"]
    supplier_emails = [
        m
        for m in mails
        if m.get("delivery") == "received" or bool(m.get("files"))
    ]
    reservation_emails = [
        m
        for m in mails
        if (m.get("to") or "").lower() == desk
        or (m.get("body") or "").startswith("HOLD ")
        or (m.get("body") or "").startswith("STATUS ")
        or m.get("delivery") == "delivered"
    ]
    task_chats = [c for c in room_records["chat"] if c.get("link") == task_id]
    task_handoffs = [h for h in room_records["handoffs"] if h.get("task") == task_id]
    task_reminders = [r for r in room_records["reminders"] if r.get("task") == task_id]

    sections = {
        "agreements_amendments": agreements_amendments,
        "quotations": quotations,
        "supplier_emails": supplier_emails,
        "policies": room_records["policy"],
        "signoffs": room_records["signoffs"],
        "vp_chat": task_chats if task_chats else room_records["chat"],
        "handoffs": task_handoffs,
        "reservation_emails": reservation_emails,
        "reminders": task_reminders,
    }

    return {
        "authorized": True,
        "question_id": eval_res["question_id"],
        "org": org,
        "room": room,
        "task_id": task_id,
        "at_ist": eval_res["at_ist"],
        "viewer_label": eval_res["viewer_label"],
        "eval": eval_res,
        "explanation": eval_res["explanation"],
        "winning": winning,
        "rejected_by_category": _categorize_rejected_lines(eval_res["explanation"]),
        "sections": sections,
        "room_records": room_records,
    }


def inspect_live_capabilities(
    ctx: solve.Context,
    question: dict[str, Any],
    viewer_override: Optional[str] = None,
) -> dict[str, Any]:
    """Determine which live simulation actions are valid for the active question and viewer."""
    eval_res = evaluate_question(ctx, question, viewer_override=viewer_override)
    if not eval_res["authorized"]:
        return {
            "authorized": False,
            "can_vp_pause": False,
            "can_vp_resume": False,
            "can_replay": False,
            "can_handoff": False,
            "can_receipt": False,
            "can_revoke": False,
            "reason": "Access denied or unauthorized for active viewer.",
        }

    eff_q = apply_viewer_override(question, viewer_override)
    org = eff_q["org"]
    task_id = eff_q["task"]
    q_sec = solve.parse_ts_sec(eff_q["at"])
    res = eval_res["answer"]
    ag = res["agreement"]
    ap = res["approval"]
    fu = res["followup"]
    cutoff_sec = solve.parse_ts_sec(ag["cutoff"])
    task_at, _ = ctx.task_times[(org, task_id)]

    has_approval = ap is not None
    is_paused = bool(ap["paused"]) if has_approval else False
    has_receipt = fu["receipt"] is not None
    can_receipt_time = (not has_receipt) and (q_sec < cutoff_sec) and (min(q_sec, cutoff_sec - 1) >= task_at)
    owner_staff = ctx.staff_by_id.get((org, fu["owner"]))
    lead_staff = next(
        (
            ctx.staff_by_id[(org, lid)]
            for lid in sorted(ctx.leads_by_org.get(org, ()))
            if (ctx.staff_by_id.get((org, lid)) or {}).get("email")
        ),
        None,
    )
    has_sender_email = bool((owner_staff or {}).get("email") or (lead_staff or {}).get("email"))
    has_alt_staff = any(
        s_org == org and sid != fu["owner"]
        for (s_org, sid) in ctx.staff_by_id.keys()
    )

    return {
        "authorized": True,
        "can_vp_pause": has_approval and (not is_paused),
        "can_vp_resume": has_approval and is_paused,
        "can_replay": True,
        "can_handoff": has_alt_staff,
        "can_receipt": can_receipt_time and has_sender_email,
        "can_revoke": True,
        "reason": "Authorized",
    }


def _next_sim_event_id(
    ctx: solve.Context,
    table: str,
    org: str,
    room: str,
    tag: str,
    task_id: str,
) -> str:
    """Generate a deterministic monotonic zui_XXXX ID sorting after existing records."""
    by_key = ctx.records_by_key[table]
    seq = 1
    for key in by_key.keys():
        rid = key[-1]
        if rid.startswith("zui_") and len(rid) >= 9 and rid[4:8].isdigit():
            seq = max(seq, int(rid[4:8]) + 1)
    while True:
        cand = f"zui_{seq:04d}_{tag}_{task_id}"
        dkey: tuple[str, ...] = (org, cand) if table in ("staff", "tasks") else (org, room, cand)
        if dkey not in by_key:
            return cand
        seq += 1


def build_live_event(
    ctx: solve.Context,
    question: dict[str, Any],
    action_kind: str,
    viewer_override: Optional[str] = None,
    last_event: Optional[dict[str, Any]] = None,
) -> tuple[str, dict[str, Any], str]:
    """Construct a deterministic live event for the active authorized question."""
    eff_q = apply_viewer_override(question, viewer_override)
    res = solve.answer(eff_q, ctx)
    if not is_authorized_answer(res):
        raise PermissionError(
            f"Unauthorized: viewer {eff_q['viewer']} lacks access for question {eff_q['id']}."
        )

    org = eff_q["org"]
    task_id = eff_q["task"]
    room = ctx.tasks_by_key[(org, task_id)]["room"]
    q_sec = solve.parse_ts_sec(eff_q["at"])
    ag = res["agreement"]
    ap = res["approval"]
    fu = res["followup"]

    if action_kind == "duplicate_replay":
        if last_event is not None and isinstance(last_event.get("record"), dict) and last_event.get("table"):
            rec_copy = copy.deepcopy(last_event["record"])
            tbl = str(last_event["table"])
            return tbl, rec_copy, f"Replay last live event {rec_copy['id']} ({tbl})"
        tbl, rec = agent._pick_replay_event(ctx, org, task_id)
        return tbl, copy.deepcopy(rec), f"Replay existing record {rec['id']} ({tbl})"

    if action_kind in ("vp_pause", "vp_resume"):
        if ap is None:
            raise ValueError("No active policy/approval group is available for VP chat control at this stop.")
        policy = ctx.records_by_key["policy"][(org, room, ap["policy"])]
        vp_id = policy["vp"]
        instr_id = ap.get("instruction")
        instr_rec = ctx.records_by_key["chat"].get((org, room, instr_id)) if instr_id else None
        prev_sec = solve.parse_ts_sec(instr_rec["at"]) if instr_rec else -1

        if action_kind == "vp_pause" and prev_sec < q_sec - 60:
            event_at = solve.format_ist(q_sec - 60)
        elif action_kind == "vp_resume" and prev_sec < q_sec:
            event_at = eff_q["at"] if prev_sec >= q_sec - 60 else solve.format_ist(q_sec)
        elif prev_sec < q_sec:
            event_at = solve.format_ist(q_sec)
        else:
            event_at = eff_q["at"]

        eid = _next_sim_event_id(ctx, "chat", org, room, action_kind, task_id)
        text = (
            "Pause supplier contact — hold external outreach pending live VP review."
            if action_kind == "vp_pause"
            else "Resume supplier contact — capacity hold may proceed."
        )
        event = {
            "id": eid,
            "org": org,
            "room": room,
            "at": event_at,
            "writer": vp_id,
            "text": text,
            "link": task_id,
        }
        return "chat", event, f"{action_kind} by VP {vp_id} at {event_at}"

    if action_kind == "accepted_handoff":
        curr_owner = fu["owner"]
        alt_owner = next(
            (sid for (s_org, sid) in sorted(ctx.staff_by_id) if s_org == org and sid != curr_owner),
            None,
        )
        if alt_owner is None:
            raise ValueError(f"No alternate staff member found in org {org} for handoff.")
        eid = _next_sim_event_id(ctx, "handoffs", org, room, "handoff", task_id)
        event = {
            "id": eid,
            "org": org,
            "room": room,
            "at": eff_q["at"],
            "task": task_id,
            "to": alt_owner,
            "status": "accepted",
        }
        return "handoffs", event, f"Accepted handoff {curr_owner} -> {alt_owner} at {eff_q['at']}"

    if action_kind == "valid_receipt":
        if fu["receipt"] is not None:
            raise ValueError(f"Task {task_id} already has receipt {fu['receipt']}.")
        cutoff_sec = solve.parse_ts_sec(ag["cutoff"])
        task_at, _ = ctx.task_times[(org, task_id)]
        if q_sec >= cutoff_sec:
            raise ValueError(f"Question time {eff_q['at']} is at/after agreement cutoff {ag['cutoff']}.")
        m_sec = min(q_sec, cutoff_sec - 60)
        if m_sec < task_at:
            m_sec = min(q_sec, cutoff_sec - 1)
        if m_sec < task_at:
            raise ValueError("Cannot place a valid reservation receipt within [task_at, cutoff_sec).")

        owner_staff = ctx.staff_by_id.get((org, fu["owner"]))
        sender_email = (owner_staff or {}).get("email") or ""
        if not sender_email:
            for lid in sorted(ctx.leads_by_org.get(org, ())):
                lead_email = (ctx.staff_by_id.get((org, lid)) or {}).get("email") or ""
                if lead_email:
                    sender_email = lead_email
                    break
        if not sender_email:
            raise ValueError("No valid sender email found for task owner or org lead.")

        m_at = solve.format_ist(m_sec)
        eid = _next_sim_event_id(ctx, "mail", org, room, "receipt", task_id)
        event = {
            "id": eid,
            "org": org,
            "room": room,
            "at": m_at,
            "thread": f"zui_thread_{task_id}",
            "sender": sender_email,
            "to": ag["desk"],
            "subject": f"HOLD {ag['lot']}",
            "body": f"HOLD {ag['lot']} / Simulated live capacity hold delivery receipt.",
            "delivery": "delivered",
            "files": [],
        }
        return "mail", event, f"Valid HOLD receipt delivered to {ag['desk']} at {m_at}"

    if action_kind == "access_revoke":
        eid = _next_sim_event_id(ctx, "access", org, room, "revoke", eff_q["viewer"])
        event = {
            "id": eid,
            "org": org,
            "room": room,
            "at": eff_q["at"],
            "viewer": eff_q["viewer"],
            "state": "revoke",
        }
        return "access", event, f"Access revoke for {eff_q['viewer']} at {eff_q['at']}"

    raise ValueError(f"Unsupported live simulation action: {action_kind!r}")


def _candidate_questions_for_event(
    ctx: solve.Context,
    table: str,
    event: dict[str, Any],
) -> list[dict[str, Any]]:
    """Identify questions potentially touched by event before mutation for changed-count parity."""
    org = event.get("org")
    if not isinstance(org, str) or not org:
        return []
    room = event.get("room")
    if table == "tasks":
        task_ids = [event["id"]] if event.get("id") else []
    elif table in ("handoffs", "reminders"):
        task_ids = [event["task"]] if event.get("task") else []
    elif table == "chat":
        task_ids = [event["link"]] if event.get("link") else []
    elif table == "staff":
        task_ids = list(ctx.tasks_by_org.get(org, ()))
    else:
        task_ids = list(ctx.tasks_by_room.get((org, room), ())) if room else []

    out: list[dict[str, Any]] = []
    for tid in task_ids:
        out.extend(ctx.questions_by_task.get((org, tid), ()))
    return out


def apply_live_event_and_diff(
    ctx: solve.Context,
    question: dict[str, Any],
    table: str,
    event: dict[str, Any],
    viewer_override: Optional[str] = None,
) -> dict[str, Any]:
    """Apply live event to isolated Context, measure timings & diffs, and enforce post-revocation redaction."""
    before_eval = evaluate_question(ctx, question, viewer_override=viewer_override)
    if not before_eval["authorized"]:
        raise PermissionError(
            f"Unauthorized: viewer {before_eval['viewer']} lacks access for question {before_eval['question_id']}."
        )

    eff_q = apply_viewer_override(question, viewer_override)
    candidate_qs = _candidate_questions_for_event(ctx, table, event)
    q_by_id = {q["id"]: q for q in candidate_qs}
    before_q_answers = {q["id"]: solve.answer(q, ctx) for q in candidate_qs}

    store_before = len(ctx.tables.get(table, ()))
    t0 = time.perf_counter()
    ev = solve.apply_event(ctx, table, copy.deepcopy(event))
    apply_ms = (time.perf_counter() - t0) * 1000.0
    store_after = len(ctx.tables.get(table, ()))

    t1 = time.perf_counter()
    changed_qids: list[str] = []
    for qid in ev["affected_questions"]:
        q_obj = q_by_id.get(qid)
        if q_obj is None:
            continue
        if solve.answer(q_obj, ctx) != before_q_answers.get(qid):
            changed_qids.append(qid)
    recompute_ms = (time.perf_counter() - t1) * 1000.0

    after_eval = evaluate_question(ctx, question, viewer_override=viewer_override)
    affected_count = len(ev["affected_questions"])
    changed_count = len(changed_qids)

    if not after_eval["authorized"]:
        redacted_event = {
            "table": table,
            "id": event.get("id"),
            "org": event.get("org"),
            "state": event.get("state") if table == "access" else "<redacted>",
            "redacted": True,
        }
        return {
            "authorized": False,
            "table": table,
            "event": redacted_event,
            "duplicate": bool(ev["duplicate"]),
            "conflict": bool(ev["conflict"]),
            "store_before": store_before,
            "store_after": store_after,
            "affected_tasks": [],
            "affected_questions": [],
            "affected_questions_count": affected_count,
            "changed_questions_count": changed_count,
            "timing_ms": {
                "apply_ms": round(apply_ms, 4),
                "recompute_ms": round(recompute_ms, 4),
                "total_ms": round(apply_ms + recompute_ms, 4),
            },
            "before_eval": {
                "authorized": False,
                "question_id": eff_q["id"],
                "answer": {group: None for group in solve.GROUPS},
                "explanation": after_eval["explanation"],
            },
            "after_eval": after_eval,
            "before_answer": {group: None for group in solve.GROUPS},
            "after_answer": after_eval["answer"],
            "after_draft": None,
            "diff_rows": [],
        }

    diff_rows = compute_structured_group_diff(before_eval["answer"], after_eval["answer"])
    return {
        "authorized": True,
        "table": table,
        "event": copy.deepcopy(event),
        "duplicate": bool(ev["duplicate"]),
        "conflict": bool(ev["conflict"]),
        "store_before": store_before,
        "store_after": store_after,
        "affected_tasks": list(ev["affected_tasks"]),
        "affected_questions": list(ev["affected_questions"]),
        "affected_questions_count": affected_count,
        "changed_questions_count": changed_count,
        "timing_ms": {
            "apply_ms": round(apply_ms, 4),
            "recompute_ms": round(recompute_ms, 4),
            "total_ms": round(apply_ms + recompute_ms, 4),
        },
        "before_eval": before_eval,
        "after_eval": after_eval,
        "before_answer": before_eval["answer"],
        "after_answer": after_eval["answer"],
        "after_draft": after_eval["supplier_draft"],
        "diff_rows": diff_rows,
    }

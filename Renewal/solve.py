"""Offline deterministic solver for the WorkElate Renewal track (Python 3.9+ stdlib only)."""
from __future__ import annotations

import argparse
import bisect
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any, Optional

TABLES = [
    "access",
    "chat",
    "documents",
    "handoffs",
    "mail",
    "policy",
    "reminders",
    "signoffs",
    "staff",
    "tasks",
]
GROUPS = ["agreement", "price", "approval", "followup", "next"]

IST = timezone(timedelta(hours=5, minutes=30))

_LOT_RE = re.compile(r"(?m)^Schedule\s+([A-Za-z0-9_-]+)\b")
_SUPPLIER_RE = re.compile(r"Only offers from\s+([^\s<>]+@[^\s<>]+?)\s+count\b", re.I)
_DESK_CUTOFF_RE = re.compile(
    r"Write to\s+([^\s<>]+@[^\s<>]+)\s+before\s+"
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2}))",
    re.I,
)
_MONEY_RE = re.compile(
    r"^\s*([^|\n]+?)\s*\|\s*INR\s+([0-9][0-9,]*)\s*\|\s*(month|year|once)\s*$",
    re.M | re.I,
)


def parse_ts_sec(ts_str: str) -> int:
    """Parse ISO-8601 timestamp string (treating trailing Z as +00:00) to UTC epoch seconds."""
    if ts_str.endswith("Z"):
        ts_str = ts_str[:-1] + "+00:00"
    return int(datetime.fromisoformat(ts_str).timestamp())


def format_ist(epoch_sec: int) -> str:
    """Format UTC epoch seconds as India Standard Time to the minute (%Y-%m-%dT%H:%M+05:30)."""
    return datetime.fromtimestamp(epoch_sec, tz=IST).strftime("%Y-%m-%dT%H:%M+05:30")


def parse_money_lines(text: str) -> dict[str, dict[str, int]]:
    """Parse pipe-delimited INR money lines into integer annualized recurring and once-off maps."""
    annual: dict[str, int] = {}
    once: dict[str, int] = {}
    for match in _MONEY_RE.finditer(text or ""):
        label = match.group(1).strip().lower()
        amount = int(match.group(2).replace(",", ""))
        unit = match.group(3).lower()
        if unit == "month":
            annual[label] = annual.get(label, 0) + amount * 12
        elif unit == "year":
            annual[label] = annual.get(label, 0) + amount
        else:
            once[label] = once.get(label, 0) + amount
    return {"annual": annual, "once": once}


def parse_agreement_fields(doc: dict[str, Any]) -> dict[str, Any]:
    """Extract lot, supplier_sender, desk, cutoff_sec, and original annualized fleet charge."""
    text = doc.get("text") or ""
    lot = doc.get("lot") or ""
    if not lot:
        m_lot = _LOT_RE.search(text)
        lot = m_lot.group(1) if m_lot else ""
    m_sup = _SUPPLIER_RE.search(text)
    supplier_sender = m_sup.group(1).lower() if m_sup else ""
    m_dc = _DESK_CUTOFF_RE.search(text)
    desk = m_dc.group(1).lower() if m_dc else ""
    cutoff_sec = parse_ts_sec(m_dc.group(2)) if m_dc else None
    money = parse_money_lines(text)
    original = money["annual"].get("fleet", 0)
    return {
        "lot": lot,
        "supplier_sender": supplier_sender,
        "desk": desk,
        "cutoff_sec": cutoff_sec,
        "original": original,
    }


def _round_bps(increase: int, current: int) -> int:
    """Integer round-half-away-from-zero of 10000 * increase / current."""
    num = 10000 * increase
    den = current
    if num >= 0:
        return (2 * num + den) // (2 * den)
    return -((2 * (-num) + den) // (2 * den))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def load_tables(folder: str | Path) -> dict[str, list[dict[str, Any]]]:
    """Load all 10 input JSONL tables from folder."""
    base = Path(folder)
    return {name: _read_jsonl(base / f"{name}.jsonl") for name in TABLES}


def load_questions(folder: str | Path) -> list[dict[str, Any]]:
    """Load questions.jsonl from folder."""
    return _read_jsonl(Path(folder) / "questions.jsonl")


def _dedupe_tables(tables: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    deduped: dict[str, list[dict[str, Any]]] = {}
    for name in TABLES:
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for rec in tables.get(name, ()):
            rid = rec["id"]
            if rid not in seen:
                seen.add(rid)
                out.append(rec)
        deduped[name] = out
    return deduped


@dataclass
class Context:
    seen: dict[str, set[str]] = field(default_factory=lambda: {t: set() for t in TABLES})
    tables: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: {t: [] for t in TABLES})

    # Pre-parsed metadata (keyed by record id, never mutating input dicts)
    at_sec: dict[tuple[str, str], int] = field(default_factory=dict)
    doc_eff_sec: dict[str, int] = field(default_factory=dict)
    doc_access_ends_sec: dict[str, Optional[int]] = field(default_factory=dict)
    doc_meta: dict[str, dict[str, Any]] = field(default_factory=dict)
    mail_meta: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    task_times: dict[str, tuple[int, int]] = field(default_factory=dict)
    reminder_due_sec: dict[str, int] = field(default_factory=dict)

    # Staff & task lookups
    staff_by_id: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    staff_by_email: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    leads_by_org: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    tasks_by_key: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    tasks_by_room: dict[tuple[str, str], list[str]] = field(default_factory=lambda: defaultdict(list))
    tasks_by_org: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    # Sorted index buckets: tuples always place rec["id"] before dict
    # General (at_sec, 0, id, rec) tuples allow Python 3.9 bisect via (ts, 1) / (ts, -1)
    by_room: dict[tuple[str, str, str], list[tuple[Any, ...]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    access_by_room_viewer: dict[tuple[str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    docs_by_id: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    agreements_by_docket: dict[tuple[str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    docs_by_parent: dict[tuple[str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    quotes_by_parent_lot: dict[
        tuple[str, str, str, str], list[tuple[int, int, str, dict[str, Any]]]
    ] = field(default_factory=lambda: defaultdict(list))
    mail_by_doc: dict[tuple[str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    mail_by_to: dict[tuple[str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    handoffs_by_task: dict[tuple[str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    reminders_by_task: dict[tuple[str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    chat_by_task_writer: dict[tuple[str, str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    signoffs_by_quote_by: dict[tuple[str, str, str, str], list[tuple[int, int, str, dict[str, Any]]]] = field(
        default_factory=lambda: defaultdict(list)
    )

    questions_by_task: dict[tuple[str, str], list[dict[str, Any]]] = field(
        default_factory=lambda: defaultdict(list)
    )


def _index_record(ctx: Context, table: str, rec: dict[str, Any], sort_buckets: bool = True) -> None:
    """Pre-parse and index a deduplicated record into ctx. When sort_buckets=True, inserts sorted."""
    rid = rec["id"]
    org = rec["org"]
    room = rec.get("room")

    if table == "staff":
        ctx.staff_by_id[(org, rid)] = rec
        email = (rec.get("email") or "").lower()
        if email:
            ctx.staff_by_email[(org, email)] = rec
        if rec.get("role") == "lead":
            ctx.leads_by_org[org].add(rid)
        return

    if table == "tasks":
        t_at = parse_ts_sec(rec["at"])
        t_due = parse_ts_sec(rec["due"])
        ctx.at_sec[(table, rid)] = t_at
        ctx.task_times[rid] = (t_at, t_due)
        ctx.tasks_by_key[(org, rid)] = rec
        ctx.tasks_by_room[(org, room)].append(rid)
        ctx.tasks_by_org[org].append(rid)
        item = (t_at, 0, rid, rec)
        bucket = ctx.by_room[(table, org, room)]
        if sort_buckets:
            bisect.insort(bucket, item)
        else:
            bucket.append(item)
        return

    at_sec = parse_ts_sec(rec["at"])
    ctx.at_sec[(table, rid)] = at_sec
    item = (at_sec, 0, rid, rec)

    room_bucket = ctx.by_room[(table, org, room)]
    if sort_buckets:
        bisect.insort(room_bucket, item)
    else:
        room_bucket.append(item)

    if table == "access":
        b = ctx.access_by_room_viewer[(org, room, rec["viewer"])]
        bisect.insort(b, item) if sort_buckets else b.append(item)
    elif table == "documents":
        eff_sec = parse_ts_sec(rec["effective"])
        acc_ends = rec.get("access_ends")
        acc_ends_sec = parse_ts_sec(acc_ends) if acc_ends else None
        ctx.doc_eff_sec[rid] = eff_sec
        ctx.doc_access_ends_sec[rid] = acc_ends_sec
        ctx.docs_by_id[(org, room, rid)] = rec
        kind = rec.get("kind")
        if kind == "agreement":
            ctx.doc_meta[rid] = parse_agreement_fields(rec)
            if rec.get("status") == "signed" and rec.get("docket") is not None:
                b = ctx.agreements_by_docket[(org, room, rec["docket"])]
                bisect.insort(b, item) if sort_buckets else b.append(item)
        elif kind == "amendment":
            money = parse_money_lines(rec.get("text") or "")
            ctx.doc_meta[rid] = {
                "standby": money["annual"].get("standby vehicles", 0),
                "credit": money["annual"].get("service credit", 0),
            }
        elif kind == "quotation":
            money = parse_money_lines(rec.get("text") or "")
            annual = money["annual"].get("fleet", 0) + money["annual"].get("dispatch", 0)
            mob = money["once"].get("mobilisation", 0)
            ctx.doc_meta[rid] = {
                "annual": annual,
                "mobilisation": mob,
                "year_one": annual + mob,
            }
            if rec.get("status") == "issued" and rec.get("parent") is not None:
                q_item = (int(rec.get("revision") or 0), at_sec, rid, rec)
                qb = ctx.quotes_by_parent_lot[(org, room, rec["parent"], rec.get("lot") or "")]
                bisect.insort(qb, q_item) if sort_buckets else qb.append(q_item)

        parent = rec.get("parent")
        if parent is not None:
            pb = ctx.docs_by_parent[(org, room, parent)]
            bisect.insort(pb, item) if sort_buckets else pb.append(item)
    elif table == "mail":
        sender_lower = (rec.get("sender") or "").lower()
        to_lower = (rec.get("to") or "").lower()
        ctx.mail_meta[rid] = (at_sec, sender_lower, to_lower)
        tb = ctx.mail_by_to[(org, room, to_lower)]
        bisect.insort(tb, item) if sort_buckets else tb.append(item)
        for doc_id in set(rec.get("files") or ()):
            db = ctx.mail_by_doc[(org, room, doc_id)]
            bisect.insort(db, item) if sort_buckets else db.append(item)
    elif table == "handoffs":
        hb = ctx.handoffs_by_task[(org, room, rec["task"])]
        bisect.insort(hb, item) if sort_buckets else hb.append(item)
    elif table == "reminders":
        ctx.reminder_due_sec[rid] = parse_ts_sec(rec["due"])
        rb = ctx.reminders_by_task[(org, room, rec["task"])]
        bisect.insort(rb, item) if sort_buckets else rb.append(item)
    elif table == "chat":
        link = rec.get("link")
        if link is not None:
            cb = ctx.chat_by_task_writer[(org, room, link, rec["writer"])]
            bisect.insort(cb, item) if sort_buckets else cb.append(item)
    elif table == "signoffs":
        sb = ctx.signoffs_by_quote_by[(org, room, rec["quote"], rec["by"])]
        bisect.insort(sb, item) if sort_buckets else sb.append(item)


def prepare(tables: dict[str, list[dict[str, Any]]]) -> Context:
    """Deduplicate by (table, id), pre-parse timestamps and fields, and build sorted index buckets."""
    ctx = Context()
    for table in TABLES:
        seen_ids = ctx.seen[table]
        dest = ctx.tables[table]
        for rec in tables.get(table, ()):
            rid = rec["id"]
            if rid in seen_ids:
                continue
            seen_ids.add(rid)
            dest.append(rec)
            _index_record(ctx, table, rec, sort_buckets=False)

    for bucket in ctx.by_room.values():
        bucket.sort()
    for bucket in ctx.access_by_room_viewer.values():
        bucket.sort()
    for bucket in ctx.agreements_by_docket.values():
        bucket.sort()
    for bucket in ctx.docs_by_parent.values():
        bucket.sort()
    for bucket in ctx.quotes_by_parent_lot.values():
        bucket.sort()
    for bucket in ctx.mail_by_doc.values():
        bucket.sort()
    for bucket in ctx.mail_by_to.values():
        bucket.sort()
    for bucket in ctx.handoffs_by_task.values():
        bucket.sort()
    for bucket in ctx.reminders_by_task.values():
        bucket.sort()
    for bucket in ctx.chat_by_task_writer.values():
        bucket.sort()
    for bucket in ctx.signoffs_by_quote_by.values():
        bucket.sort()
    return ctx


def register_questions(context: Context, questions: list[dict[str, Any]]) -> None:
    """Populate context.questions_by_task[(org, task_id)] from questions."""
    qbt: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for q in questions:
        qbt[(q["org"], q["task"])].append(q)
    context.questions_by_task = qbt


def apply_event(context: Context, table: str, record: dict[str, Any]) -> dict[str, Any]:
    """Deduplicate by (table, id), index new record via shared helper, and report affected tasks/questions."""
    rid = record["id"]
    if rid in context.seen[table]:
        return {
            "duplicate": True,
            "table": table,
            "id": rid,
            "affected_tasks": [],
            "affected_questions": [],
        }

    context.seen[table].add(rid)
    context.tables[table].append(record)
    _index_record(context, table, record, sort_buckets=True)

    org = record["org"]
    room = record.get("room")
    if table == "tasks":
        affected_tasks = [rid]
    elif table in ("handoffs", "reminders"):
        task_id = record.get("task")
        affected_tasks = [task_id] if task_id else []
    elif table == "chat":
        link = record.get("link")
        affected_tasks = [link] if link else []
    elif table == "staff":
        affected_tasks = list(context.tasks_by_org.get(org, ()))
    else:
        affected_tasks = list(context.tasks_by_room.get((org, room), ()))

    affected_questions = [
        q["id"]
        for tid in affected_tasks
        for q in context.questions_by_task.get((org, tid), ())
    ]
    return {
        "duplicate": False,
        "table": table,
        "id": rid,
        "affected_tasks": affected_tasks,
        "affected_questions": affected_questions,
    }


def _latest_at(bucket: list[tuple[int, int, str, dict[str, Any]]], q_at: int) -> Optional[dict[str, Any]]:
    idx = bisect.bisect_right(bucket, (q_at, 1))
    return bucket[idx - 1][3] if idx > 0 else None


def answer(question: dict[str, Any], context: Context) -> dict[str, Any]:
    """Pure read-only indexed snapshot solver for a single question."""
    org = question["org"]
    viewer_id = question["viewer"]
    task_id = question["task"]
    q_at = parse_ts_sec(question["at"])

    task = context.tasks_by_key.get((org, task_id))
    if task is None or (org, viewer_id) not in context.staff_by_id:
        return {g: None for g in GROUPS}

    room = task["room"]
    latest_acc = _latest_at(context.access_by_room_viewer.get((org, room, viewer_id), []), q_at)
    if latest_acc is None or latest_acc.get("state") != "grant":
        return {g: None for g in GROUPS}

    # --- Agreement ---
    src_doc = context.docs_by_id.get((org, room, task["source"]))
    agreement: Optional[dict[str, Any]] = None
    if (
        src_doc is not None
        and src_doc.get("kind") == "agreement"
        and src_doc.get("status") == "signed"
        and context.at_sec[("documents", src_doc["id"])] <= q_at
        and context.doc_eff_sec[src_doc["id"]] <= q_at
    ):
        agreement = src_doc
    elif src_doc is not None and src_doc.get("docket") is not None:
        docket_bucket = context.agreements_by_docket.get((org, room, src_doc["docket"]), [])
        end_idx = bisect.bisect_right(docket_bucket, (q_at, 1))
        for i in range(end_idx - 1, -1, -1):
            cand = docket_bucket[i][3]
            if context.doc_eff_sec[cand["id"]] <= q_at:
                agreement = cand
                break

    if agreement is None:
        return {g: None for g in GROUPS}

    ag_id = agreement["id"]
    ag_fields = context.doc_meta[ag_id]
    lot = ag_fields["lot"]
    supplier_sender = ag_fields["supplier_sender"]
    desk = ag_fields["desk"]
    cutoff_sec = ag_fields["cutoff_sec"]
    original = ag_fields["original"]

    # Amendments (filter status == 'signed', at <= q_at, effective <= q_at BEFORE grouping by series)
    parent_docs = context.docs_by_parent.get((org, room, ag_id), [])
    p_end = bisect.bisect_right(parent_docs, (q_at, 1))
    latest_by_series: dict[str, dict[str, Any]] = {}
    for i in range(p_end):
        doc = parent_docs[i][3]
        if (
            doc.get("kind") == "amendment"
            and doc.get("status") == "signed"
            and context.doc_eff_sec[doc["id"]] <= q_at
        ):
            latest_by_series[doc.get("series") or doc["id"]] = doc

    riders = [d["id"] for d in latest_by_series.values()]
    current = original
    for d in latest_by_series.values():
        m = context.doc_meta[d["id"]]
        current += m["standby"] - m["credit"]

    agreement_out = {
        "source": ag_id,
        "riders": riders,
        "lot": lot,
        "desk": desk,
        "cutoff": format_ist(cutoff_sec),
        "original": original,
        "current": current,
    }

    # --- Price ---
    chosen_quote: Optional[dict[str, Any]] = None
    chosen_letter: Optional[dict[str, Any]] = None
    quote_bucket = context.quotes_by_parent_lot.get((org, room, ag_id, lot), [])
    for i in range(len(quote_bucket) - 1, -1, -1):
        _, q_doc_at, q_doc_id, q_doc = quote_bucket[i]
        if q_doc_at > q_at or context.doc_eff_sec[q_doc_id] > q_at:
            continue
        acc_ends = context.doc_access_ends_sec[q_doc_id]
        if acc_ends is not None and q_at >= acc_ends:
            continue
        mail_bucket = context.mail_by_doc.get((org, room, q_doc_id), [])
        m_end = bisect.bisect_right(mail_bucket, (q_at, 1))
        for j in range(m_end - 1, -1, -1):
            m_rec = mail_bucket[j][3]
            _, m_sender, _ = context.mail_meta[m_rec["id"]]
            if m_rec.get("delivery") == "received" and m_sender == supplier_sender:
                chosen_quote = q_doc
                chosen_letter = m_rec
                break
        if chosen_quote is not None:
            break

    if chosen_quote is not None and chosen_letter is not None:
        q_meta = context.doc_meta[chosen_quote["id"]]
        annual = q_meta["annual"]
        year_one = q_meta["year_one"]
        increase = annual - current
        bps = _round_bps(increase, current)
        price_out: Optional[dict[str, Any]] = {
            "quote": chosen_quote["id"],
            "letter": chosen_letter["id"],
            "annual": annual,
            "increase": increase,
            "bps": bps,
            "year_one": year_one,
        }
    else:
        price_out = None
        annual = 0
        year_one = 0
        increase = 0

    # --- Approval ---
    policy = _latest_at(context.by_room.get(("policy", org, room), []), q_at)
    if policy is not None and chosen_quote is not None:
        over_limit = (10000 * increase > policy["max_bps"] * current) or (
            year_one > policy["year_one_limit"]
        )
        vp_rec = _latest_at(
            context.signoffs_by_quote_by.get((org, room, chosen_quote["id"], policy["vp"]), []), q_at
        )
        fin_rec = _latest_at(
            context.signoffs_by_quote_by.get((org, room, chosen_quote["id"], policy["finance"]), []),
            q_at,
        )
        vp_dec = vp_rec.get("decision") if vp_rec else None
        fin_dec = fin_rec.get("decision") if fin_rec else None
        cleared = (fin_dec == "cleared") and (
            vp_dec == "exception" if over_limit else vp_dec in ("approved", "exception")
        )
        instr_rec = _latest_at(
            context.chat_by_task_writer.get((org, room, task_id, policy["vp"]), []), q_at
        )
        paused = bool(
            instr_rec and (instr_rec.get("text") or "").lstrip().startswith("Pause supplier contact")
        )
        approval_out: Optional[dict[str, Any]] = {
            "instruction": instr_rec["id"] if instr_rec else None,
            "paused": paused,
            "policy": policy["id"],
            "vp": vp_rec["id"] if vp_rec else None,
            "finance": fin_rec["id"] if fin_rec else None,
            "over_limit": over_limit,
            "cleared": cleared,
        }
    else:
        paused = False
        cleared = False
        approval_out = None

    # --- Follow-up ---
    task_at, task_due = context.task_times[task_id]
    handoff_bucket = context.handoffs_by_task.get((org, room, task_id), [])
    h_end = bisect.bisect_right(handoff_bucket, (q_at, 1))
    accepted_handoffs: list[tuple[int, str, str]] = []
    for i in range(h_end):
        h_at, _, h_id, h_rec = handoff_bucket[i]
        if h_rec.get("status") == "accepted":
            accepted_handoffs.append((h_at, h_id, h_rec["to"]))

    if accepted_handoffs:
        handoff_id: Optional[str] = accepted_handoffs[-1][1]
        current_owner = accepted_handoffs[-1][2]
    else:
        handoff_id = None
        current_owner = task["owner"]

    def then_owner(t: int) -> str:
        # accepted_handoffs is already sorted by (at_sec, id)
        owner = task["owner"]
        for h_at, _, h_to in accepted_handoffs:
            if h_at <= t:
                owner = h_to
            else:
                break
        return owner

    hold_prefix = f"HOLD {lot} / "
    to_bucket = context.mail_by_to.get((org, room, desk), [])
    m_start = bisect.bisect_left(to_bucket, (task_at, -1))
    upper_t = min(q_at, cutoff_sec - 1) if cutoff_sec is not None else q_at
    m_stop = bisect.bisect_right(to_bucket, (upper_t, 1))
    leads = context.leads_by_org.get(org, set())
    receipt_rec: Optional[dict[str, Any]] = None
    receipt_at: int = 0
    for i in range(m_start, m_stop):
        m_at, _, m_id, m_rec = to_bucket[i]
        if m_rec.get("delivery") != "delivered":
            continue
        if not (m_rec.get("body") or "").startswith(hold_prefix):
            continue
        _, m_sender, _ = context.mail_meta[m_id]
        sender_staff = context.staff_by_email.get((org, m_sender))
        if sender_staff is None:
            continue
        sid = sender_staff["id"]
        if sid == then_owner(m_at) or sid in leads:
            receipt_rec = m_rec
            receipt_at = m_at
            break

    if receipt_rec is not None:
        state = "kept" if receipt_at <= task_due else "late"
    elif cutoff_sec is not None and q_at >= cutoff_sec:
        state = "expired"
    elif q_at <= task_due:
        state = "open"
    else:
        state = "overdue"

    followup_out = {
        "owner": current_owner,
        "handoff": handoff_id,
        "due": format_ist(task_due),
        "state": state,
        "receipt": receipt_rec["id"] if receipt_rec else None,
    }

    # --- Next ---
    if receipt_rec is not None:
        action = "closed"
    elif state == "expired":
        action = "escalate"
    elif paused:
        action = "pause_contact"
    elif cleared:
        action = "review_price"
    else:
        action = "request_hold"

    ledger_rec = _latest_at(context.reminders_by_task.get((org, room, task_id), []), q_at)
    live = ledger_rec if (ledger_rec is not None and ledger_rec.get("status") == "open") else None
    if receipt_rec is not None or state == "expired":
        ring: Optional[str] = None
        reminder = "cancel" if live is not None else "none"
    else:
        target_ring = task_due - 900
        ring = format_ist(target_ring)
        if live is None:
            reminder = "create"
        elif live["owner"] == current_owner and context.reminder_due_sec[live["id"]] == target_ring:
            reminder = "keep"
        else:
            reminder = "replace"

    next_out = {
        "action": action,
        "reminder": reminder,
        "ring": ring,
        "ledger": ledger_rec["id"] if ledger_rec else None,
    }

    return {
        "agreement": agreement_out,
        "price": price_out,
        "approval": approval_out,
        "followup": followup_out,
        "next": next_out,
    }


def answer_naive(question: dict[str, Any], deduped_tables: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Unindexed full-list scan + per-call timestamp/regex parsing baseline."""
    org = question["org"]
    viewer_id = question["viewer"]
    task_id = question["task"]
    q_at = parse_ts_sec(question["at"])

    task = next((t for t in deduped_tables["tasks"] if t["org"] == org and t["id"] == task_id), None)
    staff_org = [s for s in deduped_tables["staff"] if s["org"] == org]
    viewer_ok = any(s["id"] == viewer_id for s in staff_org)
    if task is None or not viewer_ok:
        return {g: None for g in GROUPS}

    room = task["room"]
    acc_candidates = [
        (parse_ts_sec(a["at"]), a["id"], a)
        for a in deduped_tables["access"]
        if a["org"] == org and a["room"] == room and a["viewer"] == viewer_id and parse_ts_sec(a["at"]) <= q_at
    ]
    if not acc_candidates:
        return {g: None for g in GROUPS}
    latest_acc = max(acc_candidates)[2]
    if latest_acc.get("state") != "grant":
        return {g: None for g in GROUPS}

    room_docs = [d for d in deduped_tables["documents"] if d["org"] == org and d["room"] == room]
    src_doc = next((d for d in room_docs if d["id"] == task["source"]), None)
    agreement = None
    if (
        src_doc is not None
        and src_doc.get("kind") == "agreement"
        and src_doc.get("status") == "signed"
        and parse_ts_sec(src_doc["at"]) <= q_at
        and parse_ts_sec(src_doc["effective"]) <= q_at
    ):
        agreement = src_doc
    elif src_doc is not None and src_doc.get("docket") is not None:
        ag_cands = [
            (parse_ts_sec(d["at"]), d["id"], d)
            for d in room_docs
            if d.get("kind") == "agreement"
            and d.get("status") == "signed"
            and d.get("docket") == src_doc["docket"]
            and parse_ts_sec(d["at"]) <= q_at
            and parse_ts_sec(d["effective"]) <= q_at
        ]
        if ag_cands:
            agreement = max(ag_cands)[2]

    if agreement is None:
        return {g: None for g in GROUPS}

    ag_fields = parse_agreement_fields(agreement)
    lot = ag_fields["lot"]
    supplier_sender = ag_fields["supplier_sender"]
    desk = ag_fields["desk"]
    cutoff_sec = ag_fields["cutoff_sec"]
    original = ag_fields["original"]

    amend_cands = [
        (parse_ts_sec(d["at"]), d["id"], d)
        for d in room_docs
        if d.get("kind") == "amendment"
        and d.get("status") == "signed"
        and d.get("parent") == agreement["id"]
        and parse_ts_sec(d["at"]) <= q_at
        and parse_ts_sec(d["effective"]) <= q_at
    ]
    amend_cands.sort()
    latest_by_series: dict[str, dict[str, Any]] = {}
    for _, _, d in amend_cands:
        latest_by_series[d.get("series") or d["id"]] = d

    riders = [d["id"] for d in latest_by_series.values()]
    current = original
    for d in latest_by_series.values():
        money = parse_money_lines(d.get("text") or "")
        current += money["annual"].get("standby vehicles", 0) - money["annual"].get("service credit", 0)

    agreement_out = {
        "source": agreement["id"],
        "riders": riders,
        "lot": lot,
        "desk": desk,
        "cutoff": format_ist(cutoff_sec),
        "original": original,
        "current": current,
    }

    room_mail = [
        m for m in deduped_tables["mail"] if m["org"] == org and m["room"] == room and parse_ts_sec(m["at"]) <= q_at
    ]
    quote_cands = []
    for d in room_docs:
        if (
            d.get("kind") == "quotation"
            and d.get("status") == "issued"
            and d.get("parent") == agreement["id"]
            and (d.get("lot") or "") == lot
            and parse_ts_sec(d["at"]) <= q_at
            and parse_ts_sec(d["effective"]) <= q_at
            and (d.get("access_ends") is None or q_at < parse_ts_sec(d["access_ends"]))
        ):
            qual_mails = [
                (parse_ts_sec(m["at"]), m["id"], m)
                for m in room_mail
                if m.get("delivery") == "received"
                and (m.get("sender") or "").lower() == supplier_sender
                and d["id"] in (m.get("files") or ())
            ]
            if qual_mails:
                quote_cands.append((int(d.get("revision") or 0), parse_ts_sec(d["at"]), d["id"], d, max(qual_mails)[2]))

    if quote_cands:
        _, _, _, chosen_quote, chosen_letter = max(quote_cands)
        q_money = parse_money_lines(chosen_quote.get("text") or "")
        annual = q_money["annual"].get("fleet", 0) + q_money["annual"].get("dispatch", 0)
        year_one = annual + q_money["once"].get("mobilisation", 0)
        increase = annual - current
        price_out: Optional[dict[str, Any]] = {
            "quote": chosen_quote["id"],
            "letter": chosen_letter["id"],
            "annual": annual,
            "increase": increase,
            "bps": _round_bps(increase, current),
            "year_one": year_one,
        }
    else:
        chosen_quote = None
        price_out = None
        annual = 0
        year_one = 0
        increase = 0

    policy_cands = [
        (parse_ts_sec(p["at"]), p["id"], p)
        for p in deduped_tables["policy"]
        if p["org"] == org and p["room"] == room and parse_ts_sec(p["at"]) <= q_at
    ]
    if policy_cands and chosen_quote is not None:
        policy = max(policy_cands)[2]
        over_limit = (10000 * increase > policy["max_bps"] * current) or (
            year_one > policy["year_one_limit"]
        )
        room_signoffs = [
            (parse_ts_sec(s["at"]), s["id"], s)
            for s in deduped_tables["signoffs"]
            if s["org"] == org
            and s["room"] == room
            and s["quote"] == chosen_quote["id"]
            and parse_ts_sec(s["at"]) <= q_at
        ]
        vp_cands = [item for item in room_signoffs if item[2]["by"] == policy["vp"]]
        fin_cands = [item for item in room_signoffs if item[2]["by"] == policy["finance"]]
        vp_rec = max(vp_cands)[2] if vp_cands else None
        fin_rec = max(fin_cands)[2] if fin_cands else None
        vp_dec = vp_rec.get("decision") if vp_rec else None
        fin_dec = fin_rec.get("decision") if fin_rec else None
        cleared = (fin_dec == "cleared") and (
            vp_dec == "exception" if over_limit else vp_dec in ("approved", "exception")
        )
        chat_cands = [
            (parse_ts_sec(c["at"]), c["id"], c)
            for c in deduped_tables["chat"]
            if c["org"] == org
            and c["room"] == room
            and c.get("link") == task_id
            and c["writer"] == policy["vp"]
            and parse_ts_sec(c["at"]) <= q_at
        ]
        instr_rec = max(chat_cands)[2] if chat_cands else None
        paused = bool(
            instr_rec and (instr_rec.get("text") or "").lstrip().startswith("Pause supplier contact")
        )
        approval_out: Optional[dict[str, Any]] = {
            "instruction": instr_rec["id"] if instr_rec else None,
            "paused": paused,
            "policy": policy["id"],
            "vp": vp_rec["id"] if vp_rec else None,
            "finance": fin_rec["id"] if fin_rec else None,
            "over_limit": over_limit,
            "cleared": cleared,
        }
    else:
        paused = False
        cleared = False
        approval_out = None

    task_at = parse_ts_sec(task["at"])
    task_due = parse_ts_sec(task["due"])
    accepted_handoffs = sorted(
        (parse_ts_sec(h["at"]), h["id"], h["to"])
        for h in deduped_tables["handoffs"]
        if h["org"] == org
        and h["room"] == room
        and h["task"] == task_id
        and h.get("status") == "accepted"
        and parse_ts_sec(h["at"]) <= q_at
    )
    if accepted_handoffs:
        handoff_id: Optional[str] = accepted_handoffs[-1][1]
        current_owner = accepted_handoffs[-1][2]
    else:
        handoff_id = None
        current_owner = task["owner"]

    staff_by_email = {s["email"].lower(): s for s in staff_org}
    lead_ids = {s["id"] for s in staff_org if s.get("role") == "lead"}
    hold_prefix = f"HOLD {lot} / "

    def then_owner(t: int) -> str:
        owner = task["owner"]
        for h_at, _, h_to in accepted_handoffs:
            if h_at <= t:
                owner = h_to
            else:
                break
        return owner

    deliv_cands = []
    for m in room_mail:
        m_at = parse_ts_sec(m["at"])
        if (
            task_at <= m_at < cutoff_sec
            and m.get("delivery") == "delivered"
            and (m.get("to") or "").lower() == desk
            and (m.get("body") or "").startswith(hold_prefix)
        ):
            st = staff_by_email.get((m.get("sender") or "").lower())
            if st is not None and (st["id"] == then_owner(m_at) or st["id"] in lead_ids):
                deliv_cands.append((m_at, m["id"], m))

    if deliv_cands:
        receipt_at, _, receipt_rec = min(deliv_cands)
        state = "kept" if receipt_at <= task_due else "late"
    else:
        receipt_rec = None
        if cutoff_sec is not None and q_at >= cutoff_sec:
            state = "expired"
        elif q_at <= task_due:
            state = "open"
        else:
            state = "overdue"

    followup_out = {
        "owner": current_owner,
        "handoff": handoff_id,
        "due": format_ist(task_due),
        "state": state,
        "receipt": receipt_rec["id"] if receipt_rec else None,
    }

    if receipt_rec is not None:
        action = "closed"
    elif state == "expired":
        action = "escalate"
    elif paused:
        action = "pause_contact"
    elif cleared:
        action = "review_price"
    else:
        action = "request_hold"

    rem_cands = [
        (parse_ts_sec(r["at"]), r["id"], r)
        for r in deduped_tables["reminders"]
        if r["org"] == org and r["room"] == room and r["task"] == task_id and parse_ts_sec(r["at"]) <= q_at
    ]
    ledger_rec = max(rem_cands)[2] if rem_cands else None
    live = ledger_rec if (ledger_rec is not None and ledger_rec.get("status") == "open") else None
    if receipt_rec is not None or state == "expired":
        ring: Optional[str] = None
        reminder = "cancel" if live is not None else "none"
    else:
        target_ring = task_due - 900
        ring = format_ist(target_ring)
        if live is None:
            reminder = "create"
        elif live["owner"] == current_owner and parse_ts_sec(live["due"]) == target_ring:
            reminder = "keep"
        else:
            reminder = "replace"

    next_out = {
        "action": action,
        "reminder": reminder,
        "ring": ring,
        "ledger": ledger_rec["id"] if ledger_rec else None,
    }

    return {
        "agreement": agreement_out,
        "price": price_out,
        "approval": approval_out,
        "followup": followup_out,
        "next": next_out,
    }


def _staff_label(context: Context, org: str, staff_id: str) -> str:
    rec = context.staff_by_id.get((org, staff_id))
    if rec is None:
        return staff_id
    return f"{rec['name']} ({rec['role']}, {staff_id})"


def explain_question(question: dict[str, Any], context: Context) -> str:
    """Return a concise, privacy-safe human-readable evidence trace for question."""
    org = question["org"]
    viewer_id = question["viewer"]
    task_id = question["task"]
    q_at = parse_ts_sec(question["at"])

    res = answer(question, context)
    if res["agreement"] is None:
        return (
            f"Question {question['id']} at {format_ist(q_at)}: "
            f"Access denied or unauthorized for viewer {viewer_id} in org {org}. "
            "No task details disclosed."
        )

    task = context.tasks_by_key[(org, task_id)]
    room = task["room"]
    ag = res["agreement"]
    pr = res["price"]
    ap = res["approval"]
    fu = res["followup"]
    nx = res["next"]

    lines = [
        f"Question {question['id']} at {format_ist(q_at)} | Viewer: {_staff_label(context, org, viewer_id)} | Task: {task_id}",
        (
            f"Owner: {_staff_label(context, org, fu['owner'])} "
            + (f"(via accepted handoff {fu['handoff']})" if fu["handoff"] else "(original task owner)")
            + f" | Due: {fu['due']} | Status: {fu['state']} | Receipt: {fu['receipt'] or 'none'}"
        ),
        (
            f"Agreement: {ag['source']} | Lot: {ag['lot']} | Desk: {ag['desk']} | Cutoff: {ag['cutoff']} | "
            f"Original: INR {ag['original']:,}/yr | Current: INR {ag['current']:,}/yr | Riders: {ag['riders']}"
        ),
    ]
    if pr is not None:
        lines.append(
            f"Price: Quote {pr['quote']} via mail {pr['letter']} | Annual: INR {pr['annual']:,}/yr | "
            f"Increase: INR {pr['increase']:,}/yr ({pr['bps']} bps) | Year-one: INR {pr['year_one']:,}"
        )
    if ap is not None:
        lines.append(
            f"Approval: Policy {ap['policy']} | VP signoff: {ap['vp']} | Finance signoff: {ap['finance']} | "
            f"Over limit: {ap['over_limit']} | Cleared: {ap['cleared']} | "
            f"VP chat instruction: {ap['instruction']} | Paused: {ap['paused']}"
        )
    lines.append(
        f"Next: action={nx['action']} | reminder={nx['reminder']} | ring={nx['ring']} | ledger={nx['ledger']}"
    )

    # Collect rejected same-org, same-room, <= q_at records without ever touching cross-org or > q_at data
    rejected: list[str] = []
    if task["source"] != ag["source"]:
        rejected.append(f"Document {task['source']}: task source is draft/unsigned; resolved signed agreement {ag['source']}.")

    # Rejected amendments on agreement (<= q_at)
    parent_docs = context.docs_by_parent.get((org, room, ag["source"]), [])
    p_end = bisect.bisect_right(parent_docs, (q_at, 1))
    rider_set = set(ag["riders"])
    for i in range(p_end - 1, -1, -1):
        d = parent_docs[i][3]
        did = d["id"]
        if d.get("kind") == "amendment" and did not in rider_set:
            if d.get("status") != "signed":
                rejected.append(f"Amendment {did}: rejected (status={d.get('status')}, not signed).")
            elif context.doc_eff_sec[did] > q_at:
                rejected.append(
                    f"Amendment {did}: rejected (effective {format_ist(context.doc_eff_sec[did])} is after question time)."
                )
            else:
                rejected.append(f"Amendment {did}: superseded by newer signed copy in series {d.get('series')}.")
            if len(rejected) >= 3:
                break

    # Rejected quotations on agreement (<= q_at)
    if len(rejected) < 3:
        all_room_docs = context.by_room.get(("documents", org, room), [])
        d_end = bisect.bisect_right(all_room_docs, (q_at, 1))
        chosen_qid = pr["quote"] if pr else None
        ag_fields = context.doc_meta[ag["source"]]
        sup_sender = ag_fields["supplier_sender"]
        for i in range(d_end - 1, -1, -1):
            d = all_room_docs[i][3]
            did = d["id"]
            if d.get("kind") != "quotation" or d.get("parent") != ag["source"] or did == chosen_qid:
                continue
            if d.get("status") != "issued":
                rejected.append(f"Quotation {did}: rejected (status={d.get('status')}, not issued).")
            elif (d.get("lot") or "") != ag["lot"]:
                rejected.append(f"Quotation {did}: rejected (lot={d.get('lot')} != {ag['lot']}).")
            else:
                acc_ends = context.doc_access_ends_sec[did]
                if acc_ends is not None and q_at >= acc_ends:
                    rejected.append(f"Quotation {did}: rejected (access ended at {format_ist(acc_ends)}).")
                else:
                    mail_bucket = context.mail_by_doc.get((org, room, did), [])
                    m_end = bisect.bisect_right(mail_bucket, (q_at, 1))
                    has_valid_mail = any(
                        mail_bucket[j][3].get("delivery") == "received"
                        and context.mail_meta[mail_bucket[j][3]["id"]][1] == sup_sender
                        for j in range(m_end)
                    )
                    if not has_valid_mail:
                        rejected.append(
                            f"Quotation {did}: rejected (no received email from authorised supplier {sup_sender})."
                        )
            if len(rejected) >= 3:
                break

    # Rejected reservation emails or handoffs (<= q_at)
    if len(rejected) < 3:
        room_mail = context.by_room.get(("mail", org, room), [])
        m_end = bisect.bisect_right(room_mail, (q_at, 1))
        rec_id = fu["receipt"]
        hold_prefix = f"HOLD {ag['lot']} / "
        for i in range(m_end - 1, -1, -1):
            m = room_mail[i][3]
            mid = m["id"]
            if mid == rec_id:
                continue
            body = m.get("body") or ""
            _, _, m_to = context.mail_meta[mid]
            if m_to == ag["desk"] or body.startswith("HOLD ") or body.startswith("STATUS "):
                if m.get("delivery") != "delivered":
                    rejected.append(f"Mail {mid}: rejected as reservation (delivery={m.get('delivery')}).")
                elif m_to != ag["desk"]:
                    rejected.append(f"Mail {mid}: rejected as reservation (sent to {m_to}, not desk {ag['desk']}).")
                elif not body.startswith(hold_prefix):
                    rejected.append(f"Mail {mid}: rejected as reservation (body does not start with '{hold_prefix}').")
                if len(rejected) >= 3:
                    break

    if not rejected:
        # Check non-accepted handoffs or non-policy chats <= q_at
        hb = context.handoffs_by_task.get((org, room, task_id), [])
        h_end = bisect.bisect_right(hb, (q_at, 1))
        for i in range(h_end - 1, -1, -1):
            h = hb[i][3]
            if h.get("status") != "accepted":
                rejected.append(f"Handoff {h['id']}: rejected (status={h.get('status')}, not accepted).")
                break

    if rejected:
        lines.append("Rejected evidence (at <= question time):")
        for r_line in rejected:
            lines.append(f"  - {r_line}")
    return "\n".join(lines)


def main() -> int:
    cli = argparse.ArgumentParser(description="WorkElate Renewal deterministic solver.")
    cli.add_argument("folder", type=Path, help="Directory containing input JSONL tables and questions.jsonl")
    cli.add_argument("--inspect", action="store_true", help="List record counts for all tables + questions and exit")
    cli.add_argument("--naive", action="store_true", help="Run unindexed full-scan baseline instead of indexed solver")
    cli.add_argument("--explain", metavar="QID", help="Print concise privacy-safe evidence trace for QID")
    args = cli.parse_args()

    if args.inspect:
        for name in TABLES:
            print(name, len(_read_jsonl(args.folder / f"{name}.jsonl")))
        print("questions", len(load_questions(args.folder)))
        print("Output fields", "q", *GROUPS)
        return 0

    tables = load_tables(args.folder)
    questions = load_questions(args.folder)

    if args.explain:
        ctx = prepare(tables)
        register_questions(ctx, questions)
        target = next((q for q in questions if q["id"] == args.explain), None)
        if target is None:
            print(f"Question ID not found: {args.explain}", file=sys.stderr)
            return 1
        print(explain_question(target, ctx))
        return 0

    if args.naive:
        deduped = _dedupe_tables(tables)
        for q in questions:
            res = answer_naive(q, deduped)
            row = {"q": q["id"], **{g: res[g] for g in GROUPS}}
            print(json.dumps(row, allow_nan=False))
        return 0

    ctx = prepare(tables)
    register_questions(ctx, questions)
    for q in questions:
        res = answer(q, ctx)
        row = {"q": q["id"], **{g: res[g] for g in GROUPS}}
        print(json.dumps(row, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

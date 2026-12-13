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
    """Parse timezone-aware ISO-8601 timestamp string (treating trailing Z as +00:00) to UTC epoch seconds."""
    if not isinstance(ts_str, str) or not ts_str:
        raise ValueError(f"Timestamp must be a non-empty ISO-8601 string, got {ts_str!r}")
    if ts_str.endswith("Z"):
        ts_str = ts_str[:-1] + "+00:00"
    dt = datetime.fromisoformat(ts_str)
    if dt.tzinfo is None:
        raise ValueError(f"Naive ISO-8601 timestamp lacking UTC/offset: {ts_str!r}")
    return int(dt.timestamp())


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
    if current <= 0:
        raise ValueError(f"Current charge must be positive for BPS calculation, got {current}")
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


_TABLE_SET = frozenset(TABLES)
_ORG_SCOPED_TABLES = frozenset(("staff", "tasks"))


def _record_key(table: str, rec: dict[str, Any]) -> tuple[str, ...]:
    """Return composite isolation key for deduplication and caching."""
    if table in _ORG_SCOPED_TABLES:
        return (rec["org"], rec["id"])
    return (rec["org"], rec["room"], rec["id"])


def _dedupe_tables(tables: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    deduped: dict[str, list[dict[str, Any]]] = {}
    for name in TABLES:
        seen: dict[tuple[str, ...], dict[str, Any]] = {}
        out: list[dict[str, Any]] = []
        for rec in tables.get(name, ()):
            dkey = _record_key(name, rec)
            existing = seen.get(dkey)
            if existing is not None:
                if existing == rec:
                    continue
                raise ValueError(f"Conflicting duplicate record for ({name}, {dkey})")
            seen[dkey] = rec
            out.append(rec)
        deduped[name] = out
    return deduped


@dataclass
class Context:
    seen: dict[str, set[tuple[str, ...]]] = field(default_factory=lambda: {t: set() for t in TABLES})
    records_by_key: dict[str, dict[tuple[str, ...], dict[str, Any]]] = field(
        default_factory=lambda: {t: {} for t in TABLES}
    )
    tables: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: {t: [] for t in TABLES})

    # Pre-parsed metadata (keyed by composite isolation keys, never mutating input dicts)
    at_sec: dict[tuple[str, tuple[str, ...]], int] = field(default_factory=dict)
    doc_eff_sec: dict[tuple[str, str, str], int] = field(default_factory=dict)
    doc_access_ends_sec: dict[tuple[str, str, str], Optional[int]] = field(default_factory=dict)
    doc_meta: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    mail_meta: dict[tuple[str, str, str], tuple[int, str, str]] = field(default_factory=dict)
    task_times: dict[tuple[str, str], tuple[int, int]] = field(default_factory=dict)
    reminder_due_sec: dict[tuple[str, str, str], int] = field(default_factory=dict)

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


def _require_nonempty_str(rec: dict[str, Any], field_name: str) -> str:
    val = rec.get(field_name)
    if not isinstance(val, str) or not val:
        raise ValueError(f"Field {field_name!r} must be a non-empty string, got {val!r}")
    return val


def _optional_str(rec: dict[str, Any], field_name: str) -> Optional[str]:
    val = rec.get(field_name)
    if val is not None and not isinstance(val, str):
        raise ValueError(f"Field {field_name!r} must be a string or None, got {type(val).__name__}")
    return val


def _require_int(rec: dict[str, Any], field_name: str) -> int:
    val = rec.get(field_name)
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"Field {field_name!r} must be an integer, got {val!r}")
    return val


def _stage_record(table: str, rec: dict[str, Any]) -> dict[str, Any]:
    """Validate and pre-parse all fields of a record without mutating any Context."""
    if table not in _TABLE_SET:
        raise ValueError(f"Unknown table: {table!r}")
    if not isinstance(rec, dict):
        raise ValueError(f"Record must be a dict, got {type(rec).__name__}")

    rid = _require_nonempty_str(rec, "id")
    org = _require_nonempty_str(rec, "org")
    if table != "staff":
        room = _require_nonempty_str(rec, "room")
        dkey: tuple[str, ...] = (org, rid) if table == "tasks" else (org, room, rid)
    else:
        dkey = (org, rid)

    if table == "staff":
        email = (_optional_str(rec, "email") or "").lower()
        _optional_str(rec, "role")
        return {"dkey": dkey, "email": email}

    if table == "tasks":
        t_at = parse_ts_sec(rec.get("at"))  # type: ignore[arg-type]
        t_due = parse_ts_sec(rec.get("due"))  # type: ignore[arg-type]
        _require_nonempty_str(rec, "source")
        _require_nonempty_str(rec, "owner")
        return {"dkey": dkey, "at_sec": t_at, "due_sec": t_due}

    at_sec = parse_ts_sec(rec.get("at"))  # type: ignore[arg-type]
    if table == "access":
        _require_nonempty_str(rec, "viewer")
        _require_nonempty_str(rec, "state")
        return {"dkey": dkey, "at_sec": at_sec}

    if table == "documents":
        eff_sec = parse_ts_sec(rec.get("effective"))  # type: ignore[arg-type]
        acc_ends = rec.get("access_ends")
        acc_ends_sec = parse_ts_sec(acc_ends) if acc_ends is not None else None
        kind = _optional_str(rec, "kind")
        _optional_str(rec, "text")
        _optional_str(rec, "lot")
        _optional_str(rec, "series")
        _optional_str(rec, "parent")
        _optional_str(rec, "docket")
        _optional_str(rec, "status")

        doc_meta: Optional[dict[str, Any]] = None
        revision = 0
        if kind == "agreement":
            doc_meta = parse_agreement_fields(rec)
            if rec.get("status") == "signed" and doc_meta["cutoff_sec"] is None:
                raise ValueError(f"Signed agreement {rid} is missing valid cutoff timestamp")
        elif kind == "amendment":
            money = parse_money_lines(rec.get("text") or "")
            doc_meta = {
                "standby": money["annual"].get("standby vehicles", 0),
                "credit": money["annual"].get("service credit", 0),
            }
        elif kind == "quotation":
            rev = rec.get("revision")
            if rev is not None:
                if isinstance(rev, bool) or not isinstance(rev, int):
                    raise ValueError(f"Quotation revision must be int, got {rev!r}")
                revision = rev
            money = parse_money_lines(rec.get("text") or "")
            annual = money["annual"].get("fleet", 0) + money["annual"].get("dispatch", 0)
            mob = money["once"].get("mobilisation", 0)
            doc_meta = {
                "annual": annual,
                "mobilisation": mob,
                "year_one": annual + mob,
            }
        return {
            "dkey": dkey,
            "at_sec": at_sec,
            "eff_sec": eff_sec,
            "acc_ends_sec": acc_ends_sec,
            "doc_meta": doc_meta,
            "revision": revision,
        }

    if table == "mail":
        sender_lower = (_optional_str(rec, "sender") or "").lower()
        to_lower = (_optional_str(rec, "to") or "").lower()
        _optional_str(rec, "body")
        _optional_str(rec, "delivery")
        files = rec.get("files")
        if files is not None:
            if not isinstance(files, (list, tuple)):
                raise ValueError(f"mail.files must be a list or tuple, got {type(files).__name__}")
            for doc_id in files:
                if not isinstance(doc_id, str) or not doc_id:
                    raise ValueError(f"mail.files entries must be non-empty strings, got {doc_id!r}")
        return {
            "dkey": dkey,
            "at_sec": at_sec,
            "sender_lower": sender_lower,
            "to_lower": to_lower,
            "files": tuple(set(files or ())),
        }

    if table == "handoffs":
        _require_nonempty_str(rec, "task")
        _require_nonempty_str(rec, "to")
        _optional_str(rec, "status")
        return {"dkey": dkey, "at_sec": at_sec}

    if table == "reminders":
        due_sec = parse_ts_sec(rec.get("due"))  # type: ignore[arg-type]
        _require_nonempty_str(rec, "task")
        _require_nonempty_str(rec, "owner")
        _optional_str(rec, "status")
        return {"dkey": dkey, "at_sec": at_sec, "due_sec": due_sec}

    if table == "chat":
        _require_nonempty_str(rec, "writer")
        _optional_str(rec, "link")
        _optional_str(rec, "text")
        return {"dkey": dkey, "at_sec": at_sec}

    if table == "signoffs":
        _require_nonempty_str(rec, "quote")
        _require_nonempty_str(rec, "by")
        _optional_str(rec, "decision")
        return {"dkey": dkey, "at_sec": at_sec}

    # policy
    _require_nonempty_str(rec, "vp")
    _require_nonempty_str(rec, "finance")
    _require_int(rec, "max_bps")
    _require_int(rec, "year_one_limit")
    return {"dkey": dkey, "at_sec": at_sec}


def _index_record(
    ctx: Context,
    table: str,
    rec: dict[str, Any],
    sort_buckets: bool = True,
    staged: Optional[dict[str, Any]] = None,
) -> None:
    """Pre-parse and index a deduplicated record into ctx. When sort_buckets=True, inserts sorted."""
    if staged is None:
        staged = _stage_record(table, rec)

    rid = rec["id"]
    org = rec["org"]
    room = rec.get("room")
    dkey = staged["dkey"]

    if table == "staff":
        ctx.staff_by_id[(org, rid)] = rec
        email = staged["email"]
        if email:
            ctx.staff_by_email[(org, email)] = rec
        if rec.get("role") == "lead":
            ctx.leads_by_org[org].add(rid)
        return

    if table == "tasks":
        t_at = staged["at_sec"]
        t_due = staged["due_sec"]
        ctx.at_sec[(table, dkey)] = t_at
        ctx.task_times[(org, rid)] = (t_at, t_due)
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

    at_sec = staged["at_sec"]
    ctx.at_sec[(table, dkey)] = at_sec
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
        doc_key = (org, room, rid)
        ctx.doc_eff_sec[doc_key] = staged["eff_sec"]
        ctx.doc_access_ends_sec[doc_key] = staged["acc_ends_sec"]
        ctx.docs_by_id[doc_key] = rec
        kind = rec.get("kind")
        if staged["doc_meta"] is not None:
            ctx.doc_meta[doc_key] = staged["doc_meta"]
        if kind == "agreement":
            if rec.get("status") == "signed" and rec.get("docket") is not None:
                b = ctx.agreements_by_docket[(org, room, rec["docket"])]
                bisect.insort(b, item) if sort_buckets else b.append(item)
        elif kind == "quotation":
            if rec.get("status") == "issued" and rec.get("parent") is not None:
                q_item = (staged["revision"], at_sec, rid, rec)
                qb = ctx.quotes_by_parent_lot[(org, room, rec["parent"], rec.get("lot") or "")]
                bisect.insort(qb, q_item) if sort_buckets else qb.append(q_item)

        parent = rec.get("parent")
        if parent is not None:
            pb = ctx.docs_by_parent[(org, room, parent)]
            bisect.insort(pb, item) if sort_buckets else pb.append(item)
    elif table == "mail":
        sender_lower = staged["sender_lower"]
        to_lower = staged["to_lower"]
        ctx.mail_meta[(org, room, rid)] = (at_sec, sender_lower, to_lower)
        tb = ctx.mail_by_to[(org, room, to_lower)]
        bisect.insort(tb, item) if sort_buckets else tb.append(item)
        for doc_id in staged["files"]:
            db = ctx.mail_by_doc[(org, room, doc_id)]
            bisect.insort(db, item) if sort_buckets else db.append(item)
    elif table == "handoffs":
        hb = ctx.handoffs_by_task[(org, room, rec["task"])]
        bisect.insort(hb, item) if sort_buckets else hb.append(item)
    elif table == "reminders":
        ctx.reminder_due_sec[(org, room, rid)] = staged["due_sec"]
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
    """Deduplicate by composite key, pre-parse timestamps and fields, and build sorted index buckets."""
    ctx = Context()
    for table in TABLES:
        seen_keys = ctx.seen[table]
        by_key = ctx.records_by_key[table]
        dest = ctx.tables[table]
        for rec in tables.get(table, ()):
            staged = _stage_record(table, rec)
            dkey = staged["dkey"]
            if dkey in by_key:
                if by_key[dkey] == rec:
                    continue
                raise ValueError(f"Conflicting duplicate record for ({table}, {dkey})")
            seen_keys.add(dkey)
            by_key[dkey] = rec
            dest.append(rec)
            _index_record(ctx, table, rec, sort_buckets=False, staged=staged)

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
    """Validate atomically, deduplicate by composite key, index, and report affected tasks/questions."""
    if table not in _TABLE_SET:
        raise ValueError(f"Unknown table: {table!r}")
    if not isinstance(record, dict):
        raise ValueError(f"Record must be a dict, got {type(record).__name__}")

    rid = _require_nonempty_str(record, "id")
    org = _require_nonempty_str(record, "org")
    room = _require_nonempty_str(record, "room") if table != "staff" else record.get("room")
    dkey = _record_key(table, record)

    by_key = context.records_by_key[table]
    if dkey in by_key:
        if by_key[dkey] == record:
            return {
                "duplicate": True,
                "conflict": False,
                "table": table,
                "id": rid,
                "affected_tasks": [],
                "affected_questions": [],
            }
        raise ValueError(f"Conflicting duplicate record for ({table}, {dkey})")

    # Pre-parse and validate all fields locally before mutating any Context field
    staged = _stage_record(table, record)

    context.seen[table].add(dkey)
    by_key[dkey] = record
    context.tables[table].append(record)
    _index_record(context, table, record, sort_buckets=True, staged=staged)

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
        "conflict": False,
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

    task_at, task_due = context.task_times[(org, task_id)]
    if task_at > q_at:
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
        and context.at_sec[("documents", (org, room, src_doc["id"]))] <= q_at
        and context.doc_eff_sec[(org, room, src_doc["id"])] <= q_at
    ):
        agreement = src_doc
    elif src_doc is not None and src_doc.get("docket") is not None:
        docket_bucket = context.agreements_by_docket.get((org, room, src_doc["docket"]), [])
        end_idx = bisect.bisect_right(docket_bucket, (q_at, 1))
        for i in range(end_idx - 1, -1, -1):
            cand = docket_bucket[i][3]
            if context.doc_eff_sec[(org, room, cand["id"])] <= q_at:
                agreement = cand
                break

    if agreement is None:
        return {g: None for g in GROUPS}

    ag_id = agreement["id"]
    ag_fields = context.doc_meta[(org, room, ag_id)]
    lot = ag_fields["lot"]
    supplier_sender = ag_fields["supplier_sender"]
    desk = ag_fields["desk"]
    cutoff_sec = ag_fields["cutoff_sec"]
    if cutoff_sec is None:
        raise ValueError(f"Signed agreement {ag_id} is missing valid cutoff timestamp")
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
            and context.doc_eff_sec[(org, room, doc["id"])] <= q_at
        ):
            latest_by_series[doc.get("series") or doc["id"]] = doc

    riders = [d["id"] for d in latest_by_series.values()]
    current = original
    for d in latest_by_series.values():
        m = context.doc_meta[(org, room, d["id"])]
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
        if q_doc_at > q_at or context.doc_eff_sec[(org, room, q_doc_id)] > q_at:
            continue
        acc_ends = context.doc_access_ends_sec[(org, room, q_doc_id)]
        if acc_ends is not None and q_at >= acc_ends:
            continue
        mail_bucket = context.mail_by_doc.get((org, room, q_doc_id), [])
        m_end = bisect.bisect_right(mail_bucket, (q_at, 1))
        for j in range(m_end - 1, -1, -1):
            m_rec = mail_bucket[j][3]
            _, m_sender, _ = context.mail_meta[(org, room, m_rec["id"])]
            if m_rec.get("delivery") == "received" and m_sender == supplier_sender:
                chosen_quote = q_doc
                chosen_letter = m_rec
                break
        if chosen_quote is not None:
            break

    if chosen_quote is not None and chosen_letter is not None:
        q_meta = context.doc_meta[(org, room, chosen_quote["id"])]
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
    handoff_bucket = context.handoffs_by_task.get((org, room, task_id), [])
    h_end = bisect.bisect_right(handoff_bucket, (q_at, 1))
    accepted_handoffs: list[tuple[int, str, str]] = []
    accepted_ts: list[int] = []
    for i in range(h_end):
        h_at, _, h_id, h_rec = handoff_bucket[i]
        if h_rec.get("status") == "accepted":
            accepted_handoffs.append((h_at, h_id, h_rec["to"]))
            accepted_ts.append(h_at)

    if accepted_handoffs:
        handoff_id: Optional[str] = accepted_handoffs[-1][1]
        current_owner = accepted_handoffs[-1][2]
    else:
        handoff_id = None
        current_owner = task["owner"]

    def then_owner(t: int) -> str:
        # accepted_handoffs is already sorted by (at_sec, id); bisect_right preserves tie-breaking
        idx = bisect.bisect_right(accepted_ts, t)
        return accepted_handoffs[idx - 1][2] if idx > 0 else task["owner"]

    hold_prefix = f"HOLD {lot} / "
    to_bucket = context.mail_by_to.get((org, room, desk), [])
    m_start = bisect.bisect_left(to_bucket, (task_at, -1))
    upper_t = min(q_at, cutoff_sec - 1)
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
        _, m_sender, _ = context.mail_meta[(org, room, m_id)]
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
    elif q_at >= cutoff_sec:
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
        elif live["owner"] == current_owner and context.reminder_due_sec[(org, room, live["id"])] == target_ring:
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
    task_at = parse_ts_sec(task["at"])
    task_due = parse_ts_sec(task["due"])
    if task_at > q_at:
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
    if cutoff_sec is None:
        raise ValueError(f"Signed agreement {agreement['id']} is missing valid cutoff timestamp")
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
    task_at, _ = context.task_times[(org, task_id)]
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
    else:
        lines.append("Price: None")
    if ap is not None:
        lines.append(
            f"Approval: Policy {ap['policy']} | VP signoff: {ap['vp']} | Finance signoff: {ap['finance']} | "
            f"Over limit: {ap['over_limit']} | Cleared: {ap['cleared']} | "
            f"VP chat instruction: {ap['instruction']} | Paused: {ap['paused']}"
        )
    else:
        lines.append("Approval: None")
    lines.append(
        f"Next: action={nx['action']} | reminder={nx['reminder']} | ring={nx['ring']} | ledger={nx['ledger']}"
    )

    # Collect rejected same-org, same-room, <= q_at records per category (never cross-org or > q_at)
    doc_rej: list[str] = []
    if task["source"] != ag["source"]:
        doc_rej.append(f"Document {task['source']}: task source is draft/unsigned; resolved signed agreement {ag['source']}.")

    # 1. Documents / Amendments (<= q_at, cap 3)
    parent_docs = context.docs_by_parent.get((org, room, ag["source"]), [])
    p_end = bisect.bisect_right(parent_docs, (q_at, 1))
    rider_set = set(ag["riders"])
    for i in range(p_end - 1, -1, -1):
        if len(doc_rej) >= 3:
            break
        d = parent_docs[i][3]
        did = d["id"]
        if d.get("kind") == "amendment" and did not in rider_set:
            if d.get("status") != "signed":
                doc_rej.append(f"Amendment {did}: rejected (status={d.get('status')}, not signed).")
            elif context.doc_eff_sec[(org, room, did)] > q_at:
                doc_rej.append(
                    f"Amendment {did}: rejected (effective {format_ist(context.doc_eff_sec[(org, room, did)])} is after question time)."
                )
            else:
                doc_rej.append(f"Amendment {did}: superseded by newer signed copy in series {d.get('series')}.")

    # 2. Quotations (<= q_at, cap 3)
    quote_rej: list[str] = []
    all_room_docs = context.by_room.get(("documents", org, room), [])
    d_end = bisect.bisect_right(all_room_docs, (q_at, 1))
    chosen_qid = pr["quote"] if pr else None
    ag_fields = context.doc_meta[(org, room, ag["source"])]
    sup_sender = ag_fields["supplier_sender"]
    cutoff_sec = ag_fields["cutoff_sec"]
    for i in range(d_end - 1, -1, -1):
        if len(quote_rej) >= 3:
            break
        d = all_room_docs[i][3]
        did = d["id"]
        if d.get("kind") != "quotation" or d.get("parent") != ag["source"] or did == chosen_qid:
            continue
        if d.get("status") != "issued":
            quote_rej.append(f"Quotation {did}: rejected (status={d.get('status')}, not issued).")
        elif (d.get("lot") or "") != ag["lot"]:
            quote_rej.append(f"Quotation {did}: rejected (lot={d.get('lot')} != {ag['lot']}).")
        elif context.doc_eff_sec[(org, room, did)] > q_at:
            quote_rej.append(
                f"Quotation {did}: rejected (effective {format_ist(context.doc_eff_sec[(org, room, did)])} is after question time)."
            )
        else:
            acc_ends = context.doc_access_ends_sec[(org, room, did)]
            if acc_ends is not None and q_at >= acc_ends:
                quote_rej.append(f"Quotation {did}: rejected (access ended at {format_ist(acc_ends)}).")
            else:
                mail_bucket = context.mail_by_doc.get((org, room, did), [])
                m_end = bisect.bisect_right(mail_bucket, (q_at, 1))
                has_valid_mail = any(
                    mail_bucket[j][3].get("delivery") == "received"
                    and context.mail_meta[(org, room, mail_bucket[j][3]["id"])][1] == sup_sender
                    for j in range(m_end)
                )
                if not has_valid_mail:
                    quote_rej.append(
                        f"Quotation {did}: rejected (no received email from authorised supplier {sup_sender})."
                    )
                else:
                    quote_rej.append(
                        f"Quotation {did}: superseded (revision {d.get('revision')} replaced by {chosen_qid})."
                    )

    # 3. Reservation Emails (<= q_at, cap 3)
    mail_rej: list[str] = []
    hb = context.handoffs_by_task.get((org, room, task_id), [])
    h_end = bisect.bisect_right(hb, (q_at, 1))
    accepted_handoffs: list[tuple[int, str, str]] = []
    accepted_ts: list[int] = []
    for i in range(h_end):
        h_at, _, h_id, h_rec = hb[i]
        if h_rec.get("status") == "accepted":
            accepted_handoffs.append((h_at, h_id, h_rec["to"]))
            accepted_ts.append(h_at)

    def then_owner(t: int) -> str:
        idx = bisect.bisect_right(accepted_ts, t)
        return accepted_handoffs[idx - 1][2] if idx > 0 else task["owner"]

    leads = context.leads_by_org.get(org, set())
    room_mail = context.by_room.get(("mail", org, room), [])
    m_end = bisect.bisect_right(room_mail, (q_at, 1))
    rec_id = fu["receipt"]
    hold_prefix = f"HOLD {ag['lot']} / "
    for i in range(m_end - 1, -1, -1):
        if len(mail_rej) >= 3:
            break
        m = room_mail[i][3]
        mid = m["id"]
        if mid == rec_id:
            continue
        body = m.get("body") or ""
        m_at, m_sender, m_to = context.mail_meta[(org, room, mid)]
        if m_to == ag["desk"] or body.startswith("HOLD ") or body.startswith("STATUS "):
            if m.get("delivery") != "delivered":
                mail_rej.append(f"Mail {mid}: rejected as reservation (delivery={m.get('delivery')}).")
            elif m_to != ag["desk"]:
                mail_rej.append(f"Mail {mid}: rejected as reservation (sent to {m_to}, not desk {ag['desk']}).")
            elif not body.startswith(hold_prefix):
                mail_rej.append(
                    f"Mail {mid}: rejected as reservation (body does not start with '{hold_prefix}')."
                )
            elif m_at < task_at:
                mail_rej.append(
                    f"Mail {mid}: rejected as reservation (sent at {format_ist(m_at)} before task creation {format_ist(task_at)})."
                )
            elif cutoff_sec is not None and m_at >= cutoff_sec:
                mail_rej.append(
                    f"Mail {mid}: rejected as reservation (sent at {format_ist(m_at)} at/after cutoff {format_ist(cutoff_sec)})."
                )
            else:
                sender_staff = context.staff_by_email.get((org, m_sender))
                sid = sender_staff["id"] if sender_staff else None
                exp_owner = then_owner(m_at)
                if sid is None or (sid != exp_owner and sid not in leads):
                    mail_rej.append(
                        f"Mail {mid}: rejected as reservation (sender {m_sender} not authorized owner {exp_owner} or lead)."
                    )
                elif rec_id is not None:
                    mail_rej.append(
                        f"Mail {mid}: post-receipt redundant delivery (first qualifying receipt {rec_id} already recorded)."
                    )

    # 4. Handoffs (<= q_at, cap 3)
    handoff_rej: list[str] = []
    for i in range(h_end - 1, -1, -1):
        if len(handoff_rej) >= 3:
            break
        h = hb[i][3]
        if h.get("status") != "accepted":
            handoff_rej.append(f"Handoff {h['id']}: rejected (status={h.get('status')}, not accepted).")

    # 5. Policy / Signoffs / VP Chat (<= q_at, cap 3)
    approval_rej: list[str] = []
    policy = _latest_at(context.by_room.get(("policy", org, room), []), q_at)
    if policy is not None:
        if chosen_qid is not None:
            room_signoffs = context.by_room.get(("signoffs", org, room), [])
            s_end = bisect.bisect_right(room_signoffs, (q_at, 1))
            over_limit = ap["over_limit"] if ap is not None else False
            for i in range(s_end - 1, -1, -1):
                if len(approval_rej) >= 3:
                    break
                s = room_signoffs[i][3]
                if s.get("quote") != chosen_qid:
                    continue
                by_id = s.get("by")
                dec = s.get("decision")
                if by_id not in (policy["vp"], policy["finance"]):
                    approval_rej.append(
                        f"Signoff {s['id']}: ignored (by {by_id}, not policy VP {policy['vp']} or finance {policy['finance']})."
                    )
                elif by_id == policy["vp"]:
                    if (over_limit and dec != "exception") or (
                        not over_limit and dec not in ("approved", "exception")
                    ):
                        approval_rej.append(f"Signoff {s['id']}: non-qualifying VP decision ({dec!r}).")
                elif by_id == policy["finance"] and dec != "cleared":
                    approval_rej.append(f"Signoff {s['id']}: non-qualifying finance decision ({dec!r}).")

        if len(approval_rej) < 3:
            room_chat = context.by_room.get(("chat", org, room), [])
            c_end = bisect.bisect_right(room_chat, (q_at, 1))
            for i in range(c_end - 1, -1, -1):
                if len(approval_rej) >= 3:
                    break
                c = room_chat[i][3]
                if c.get("link") == task_id and c.get("writer") != policy["vp"]:
                    approval_rej.append(
                        f"Chat {c['id']}: ignored for pause control (writer {c.get('writer')}, not policy VP {policy['vp']})."
                    )

        if len(approval_rej) < 3:
            room_policies = context.by_room.get(("policy", org, room), [])
            pol_end = bisect.bisect_right(room_policies, (q_at, 1))
            for i in range(pol_end - 1, -1, -1):
                if len(approval_rej) >= 3:
                    break
                p = room_policies[i][3]
                if p["id"] != policy["id"]:
                    approval_rej.append(
                        f"Policy {p['id']}: superseded by newer room policy {policy['id']}."
                    )

    rejected = doc_rej + quote_rej + mail_rej + handoff_rej + approval_rej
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
    cli.add_argument("-o", "--output", type=Path, default=None, help="Write JSONL output to UTF-8 file instead of stdout")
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
        rows = [
            json.dumps({"q": q["id"], **{g: answer_naive(q, deduped)[g] for g in GROUPS}}, allow_nan=False)
            for q in questions
        ]
    else:
        ctx = prepare(tables)
        register_questions(ctx, questions)
        rows = [
            json.dumps({"q": q["id"], **{g: answer(q, ctx)[g] for g in GROUPS}}, allow_nan=False)
            for q in questions
        ]

    if args.output is not None:
        with args.output.open("w", encoding="utf-8", newline="\n") as fh:
            for line in rows:
                fh.write(line + "\n")
    else:
        for line in rows:
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

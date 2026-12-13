"""Clean synthetic fixture builders for Renewal regression tests."""
from __future__ import annotations

import copy
from pathlib import Path
import sys
from typing import Any, Optional

RENEWAL_DIR = Path(__file__).resolve().parent.parent
if str(RENEWAL_DIR) not in sys.path:
    sys.path.insert(0, str(RENEWAL_DIR))

import solve  # noqa: E402


DEFAULT_ORG = "ACME"
DEFAULT_ROOM = "R1"


def make_staff(
    staff_id: str,
    *,
    org: str = DEFAULT_ORG,
    name: str = "Staff Member",
    email: Optional[str] = None,
    role: str = "buyer",
    active: bool = True,
) -> dict[str, Any]:
    return {
        "id": staff_id,
        "org": org,
        "name": name,
        "email": email or f"{staff_id}@acme.example",
        "role": role,
        "active": active,
    }


def make_access(
    access_id: str = "acc1",
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-14T08:00+05:30",
    viewer: str = "st_lead",
    state: str = "grant",
) -> dict[str, Any]:
    return {
        "id": access_id,
        "org": org,
        "room": room,
        "at": at,
        "viewer": viewer,
        "state": state,
    }


def make_task(
    task_id: str = "t1",
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-14T09:00+05:30",
    source: str = "doc_ag1",
    origin: str = "m_origin",
    owner: str = "st_owner",
    due: str = "2026-12-14T15:30+05:30",
    title: str = "Confirm bus reservation",
    summary: str = "Get written hold confirmation before cutoff.",
) -> dict[str, Any]:
    return {
        "id": task_id,
        "org": org,
        "room": room,
        "at": at,
        "source": source,
        "origin": origin,
        "owner": owner,
        "due": due,
        "title": title,
        "summary": summary,
    }


def make_agreement_text(
    *,
    lot: str = "LOT-12",
    fleet_line: str = "Fleet | INR 1,00,000 | month",
    extra_lines: Optional[list[str]] = None,
    supplier: str = "supplier@vendor.example",
    desk: str = "desk@vendor.example",
    cutoff: Optional[str] = "2026-12-14T17:00+05:30",
) -> str:
    lines = [
        "ACME / Vendor / Night shift renewal",
        f"Schedule {lot}. Service for the night shift. Signed by both parties.",
        fleet_line,
        "Refundable deposit | INR 1,25,000 | once",
        "One-time fit-out | INR 30,000 | once",
    ]
    if extra_lines:
        lines.extend(extra_lines)
    lines.append(f"Only offers from {supplier} count.")
    if cutoff is not None:
        lines.append(
            f"Write to {desk} before {cutoff} to keep 12 buses available. "
            "Use HOLD followed by the schedule code."
        )
    return "\n".join(lines)


def make_amendment_text(
    *,
    series: str = "A",
    standby_line: Optional[str] = "Standby vehicles | INR 10,000 | month",
    credit_line: Optional[str] = None,
    extra_lines: Optional[list[str]] = None,
) -> str:
    lines = [f"Change {series}. Replace earlier copies of this rider."]
    if standby_line:
        lines.append(standby_line)
    if credit_line:
        lines.append(credit_line)
    lines.append("One-time fit-out | INR 45,000 | once")
    if extra_lines:
        lines.extend(extra_lines)
    return "\n".join(lines)


def make_quote_text(
    *,
    lot: str = "LOT-12",
    fleet_line: str = "Fleet | INR 12,00,000 | year",
    dispatch_line: Optional[str] = "Dispatch | INR 12,000 | month",
    mobilisation_line: Optional[str] = "Mobilisation | INR 50,000 | once",
    extra_lines: Optional[list[str]] = None,
) -> str:
    lines = [
        f"Tariff letter {lot}. Quoted separately. Prices exclude taxes.",
        "Refundable deposit | INR 1,80,000 | once",
        "Optional GPS | INR 9,500 | month",
        fleet_line,
    ]
    if dispatch_line:
        lines.append(dispatch_line)
    if mobilisation_line:
        lines.append(mobilisation_line)
    if extra_lines:
        lines.extend(extra_lines)
    return "\n".join(lines)


def make_doc(
    doc_id: str,
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-01T10:00+05:30",
    kind: str = "agreement",
    title: Optional[str] = None,
    author: Optional[str] = "st_owner",
    docket: Optional[str] = "dk1",
    parent: Optional[str] = None,
    status: str = "signed",
    effective: str = "2026-12-02T10:00+05:30",
    text: Optional[str] = None,
    series: Optional[str] = None,
    revision: Optional[int] = None,
    lot: Optional[str] = None,
    access_ends: Optional[str] = None,
) -> dict[str, Any]:
    if text is None:
        if kind == "agreement":
            text = make_agreement_text(lot=lot or "LOT-12")
        elif kind == "amendment":
            text = make_amendment_text(series=series or "A")
        else:
            text = make_quote_text(lot=lot or "LOT-12")
    rec: dict[str, Any] = {
        "id": doc_id,
        "org": org,
        "room": room,
        "at": at,
        "kind": kind,
        "title": title or f"Document {doc_id}",
        "author": author,
        "docket": docket,
        "parent": parent,
        "status": status,
        "effective": effective,
        "text": text,
    }
    if series is not None:
        rec["series"] = series
    if revision is not None:
        rec["revision"] = revision
    if lot is not None:
        rec["lot"] = lot
    if kind == "quotation":
        rec["access_ends"] = access_ends
        if "lot" not in rec:
            rec["lot"] = "LOT-12"
        if "revision" not in rec:
            rec["revision"] = 1
    return rec


def make_mail(
    mail_id: str,
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-14T10:05+05:30",
    thread: str = "th1",
    sender: str = "supplier@vendor.example",
    to: str = "lead@acme.example",
    subject: str = "Renewal correspondence",
    body: str = "Please see attached tariff.",
    delivery: str = "received",
    files: Optional[list[str]] = None,
) -> dict[str, Any]:
    return {
        "id": mail_id,
        "org": org,
        "room": room,
        "at": at,
        "thread": thread,
        "sender": sender,
        "to": to,
        "subject": subject,
        "body": body,
        "delivery": delivery,
        "files": [] if files is None else list(files),
    }


def make_policy(
    policy_id: str = "pol1",
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-05T10:00+05:30",
    vp: str = "st_vp",
    finance: str = "st_fin",
    max_bps: int = 500,
    year_one_limit: int = 1500000,
    note: str = "Standard delegation.",
) -> dict[str, Any]:
    return {
        "id": policy_id,
        "org": org,
        "room": room,
        "at": at,
        "vp": vp,
        "finance": finance,
        "max_bps": max_bps,
        "year_one_limit": year_one_limit,
        "note": note,
    }


def make_signoff(
    signoff_id: str,
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-14T11:00+05:30",
    quote: str = "doc_q1",
    by: str = "st_vp",
    decision: str = "approved",
) -> dict[str, Any]:
    return {
        "id": signoff_id,
        "org": org,
        "room": room,
        "at": at,
        "quote": quote,
        "by": by,
        "decision": decision,
    }


def make_handoff(
    handoff_id: str,
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-14T11:30+05:30",
    task: str = "t1",
    to: str = "st_backup",
    status: str = "accepted",
) -> dict[str, Any]:
    return {
        "id": handoff_id,
        "org": org,
        "room": room,
        "at": at,
        "task": task,
        "to": to,
        "status": status,
    }


def make_reminder(
    reminder_id: str,
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-14T09:05+05:30",
    task: str = "t1",
    owner: str = "st_owner",
    due: str = "2026-12-14T15:15+05:30",
    status: str = "open",
) -> dict[str, Any]:
    return {
        "id": reminder_id,
        "org": org,
        "room": room,
        "at": at,
        "task": task,
        "owner": owner,
        "due": due,
        "status": status,
    }


def make_chat(
    chat_id: str,
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    at: str = "2026-12-14T11:15+05:30",
    writer: str = "st_vp",
    text: str = "Check capacity before price.",
    link: Optional[str] = "t1",
) -> dict[str, Any]:
    return {
        "id": chat_id,
        "org": org,
        "room": room,
        "at": at,
        "writer": writer,
        "text": text,
        "link": link,
    }


def make_question(
    question_id: str = "q1",
    *,
    org: str = DEFAULT_ORG,
    viewer: str = "st_lead",
    task: str = "t1",
    at: str = "2026-12-14T14:00+05:30",
    text: str = "What is the status?",
) -> dict[str, Any]:
    return {
        "id": question_id,
        "org": org,
        "viewer": viewer,
        "task": task,
        "at": at,
        "text": text,
    }


def make_base_tables(
    *,
    org: str = DEFAULT_ORG,
    room: str = DEFAULT_ROOM,
    include_amendment: bool = True,
    include_quote: bool = True,
    include_signoffs: bool = True,
    include_handoff: bool = False,
    include_reminder: bool = True,
    include_chat: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Build a complete, valid 10-table dataset with timezone-aware ISO timestamps."""
    staff = [
        make_staff("st_lead", org=org, name="Leena Lead", email="lead@acme.example", role="lead"),
        make_staff("st_owner", org=org, name="Arjun Owner", email="owner@acme.example", role="buyer"),
        make_staff("st_backup", org=org, name="Nisha Backup", email="backup@acme.example", role="buyer"),
        make_staff("st_vp", org=org, name="Vikram VP", email="vp@acme.example", role="vp"),
        make_staff("st_fin", org=org, name="Neha Finance", email="finance@acme.example", role="finance"),
    ]
    access = [make_access("acc1", org=org, room=room, at="2026-12-14T08:00+05:30", viewer="st_lead", state="grant")]
    tasks = [make_task("t1", org=org, room=room, at="2026-12-14T09:00+05:30", source="doc_ag1", owner="st_owner", due="2026-12-14T15:30+05:30")]

    documents: list[dict[str, Any]] = [
        make_doc(
            "doc_ag1",
            org=org,
            room=room,
            at="2026-12-01T10:00+05:30",
            kind="agreement",
            docket="dk1",
            parent=None,
            status="signed",
            effective="2026-12-02T10:00+05:30",
            text=make_agreement_text(lot="LOT-12"),
        )
    ]
    if include_amendment:
        documents.append(
            make_doc(
                "doc_am1",
                org=org,
                room=room,
                at="2026-12-10T10:00+05:30",
                kind="amendment",
                docket="dk1",
                parent="doc_ag1",
                status="signed",
                effective="2026-12-11T10:00+05:30",
                series="A",
                text=make_amendment_text(series="A", standby_line="Standby vehicles | INR 10,000 | month"),
            )
        )
    mail: list[dict[str, Any]] = [
        make_mail(
            "m_origin",
            org=org,
            room=room,
            at="2026-12-14T08:30+05:30",
            sender="supplier@vendor.example",
            to="owner@acme.example",
            body="Will you confirm the reservation?",
            delivery="received",
            files=[],
        )
    ]
    if include_quote:
        documents.append(
            make_doc(
                "doc_q1",
                org=org,
                room=room,
                at="2026-12-14T10:00+05:30",
                kind="quotation",
                author=None,
                docket="dk1",
                parent="doc_ag1",
                status="issued",
                effective="2026-12-14T10:00+05:30",
                revision=1,
                lot="LOT-12",
                access_ends=None,
                text=make_quote_text(
                    lot="LOT-12",
                    fleet_line="Fleet | INR 12,00,000 | year",
                    dispatch_line="Dispatch | INR 12,000 | month",
                    mobilisation_line="Mobilisation | INR 50,000 | once",
                ),
            )
        )
        mail.append(
            make_mail(
                "m_q1",
                org=org,
                room=room,
                at="2026-12-14T10:05+05:30",
                sender="supplier@vendor.example",
                to="lead@acme.example",
                body="Attached revision 1.",
                delivery="received",
                files=["doc_q1"],
            )
        )

    policy = [make_policy("pol1", org=org, room=room)]
    signoffs: list[dict[str, Any]] = []
    if include_signoffs and include_quote:
        signoffs.extend(
            [
                make_signoff("so_vp1", org=org, room=room, at="2026-12-14T11:00+05:30", quote="doc_q1", by="st_vp", decision="approved"),
                make_signoff("so_fin1", org=org, room=room, at="2026-12-14T11:05+05:30", quote="doc_q1", by="st_fin", decision="cleared"),
            ]
        )
    handoffs: list[dict[str, Any]] = []
    if include_handoff:
        handoffs.append(make_handoff("ho1", org=org, room=room))
    reminders: list[dict[str, Any]] = []
    if include_reminder:
        reminders.append(make_reminder("rem1", org=org, room=room))
    chat: list[dict[str, Any]] = []
    if include_chat:
        chat.append(make_chat("ch1", org=org, room=room))

    return {
        "access": access,
        "chat": chat,
        "documents": documents,
        "handoffs": handoffs,
        "mail": mail,
        "policy": policy,
        "reminders": reminders,
        "signoffs": signoffs,
        "staff": staff,
        "tasks": tasks,
    }


def clone_tables(tables: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    return copy.deepcopy(tables)


def eval_both(tables: dict[str, list[dict[str, Any]]], question: dict[str, Any]) -> dict[str, Any]:
    """Run indexed answer() and answer_naive(), asserting exact equality."""
    ctx = solve.prepare(tables)
    indexed = solve.answer(question, ctx)
    naive = solve.answer_naive(question, solve._dedupe_tables(tables))
    assert indexed == naive, f"Parity mismatch:\nindexed={indexed}\nnaive={naive}"
    return indexed

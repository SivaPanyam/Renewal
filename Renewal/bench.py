"""Benchmark and parity verification for Naive Baseline vs Indexed Entry."""
from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import platform
import sys
import time
import tracemalloc
from typing import Any, Optional

from solve import (
    GROUPS,
    _dedupe_tables,
    answer,
    answer_naive,
    apply_event,
    load_questions,
    load_tables,
    prepare,
    register_questions,
)

ROOT = Path(__file__).resolve().parent
DATASETS = [
    ("1,000", ROOT / "data" / "1000" / "renewal"),
    ("10,000", ROOT / "data" / "10000" / "renewal"),
]


def _run_naive_once(folder: Path, limit_q: Optional[int] = None) -> tuple[float, list[str]]:
    t0 = time.perf_counter()
    tables = load_tables(folder)
    questions = load_questions(folder)
    if limit_q is not None:
        questions = questions[:limit_q]
    deduped = _dedupe_tables(tables)
    outputs = [
        json.dumps({"q": q["id"], **{g: answer_naive(q, deduped)[g] for g in GROUPS}}, allow_nan=False)
        for q in questions
    ]
    elapsed = time.perf_counter() - t0
    return elapsed, outputs


def _run_entry_once(folder: Path) -> tuple[float, list[str]]:
    t0 = time.perf_counter()
    tables = load_tables(folder)
    questions = load_questions(folder)
    ctx = prepare(tables)
    register_questions(ctx, questions)
    outputs = [
        json.dumps({"q": q["id"], **{g: answer(q, ctx)[g] for g in GROUPS}}, allow_nan=False)
        for q in questions
    ]
    elapsed = time.perf_counter() - t0
    return elapsed, outputs


def _measure_peak_mib(fn: Any, *args: Any) -> float:
    gc.collect()
    tracemalloc.start()
    try:
        fn(*args)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    gc.collect()
    return peak_bytes / (1024.0 * 1024.0)


def _pick_synthetic_chat_event(ctx: Any, questions: list[dict[str, Any]]) -> dict[str, Any]:
    for q in questions:
        org = q["org"]
        task_id = q["task"]
        task = ctx.tasks_by_key.get((org, task_id))
        if task is None:
            continue
        room = task["room"]
        policies = ctx.by_room.get(("policy", org, room), [])
        if policies:
            vp_id = policies[-1][3]["vp"]
            return {
                "id": f"bench_synth_chat_{task_id}",
                "org": org,
                "room": room,
                "at": "2026-12-14T16:30+05:30",
                "writer": vp_id,
                "text": "Pause supplier contact pending benchmark verification.",
                "link": task_id,
            }
    q0 = questions[0]
    task = ctx.tasks_by_key[(q0["org"], q0["task"])]
    return {
        "id": f"bench_synth_chat_{q0['task']}",
        "org": q0["org"],
        "room": task["room"],
        "at": "2026-12-14T16:30+05:30",
        "writer": task["owner"],
        "text": "Pause supplier contact pending benchmark verification.",
        "link": q0["task"],
    }


def _measure_one_update(folder: Path) -> dict[str, Any]:
    tables = load_tables(folder)
    questions = load_questions(folder)
    ctx = prepare(tables)
    register_questions(ctx, questions)
    q_by_id = {q["id"]: q for q in questions}

    synth_event = _pick_synthetic_chat_event(ctx, questions)
    assert synth_event["id"] not in ctx.seen["chat"]

    gc.collect()
    t0 = time.perf_counter()
    ev1 = apply_event(ctx, "chat", synth_event)
    entry_recomputed = [
        json.dumps({"q": qid, **{g: answer(q_by_id[qid], ctx)[g] for g in GROUPS}}, allow_nan=False)
        for qid in ev1["affected_questions"]
    ]
    entry_inc_ms = (time.perf_counter() - t0) * 1000.0

    before_count = len(ctx.tables["chat"])
    ev2 = apply_event(ctx, "chat", synth_event)
    assert ev1["duplicate"] is False, f"Expected duplicate=False on new event, got {ev1}"
    assert ev2["duplicate"] is True, f"Expected duplicate=True on duplicate event, got {ev2}"
    assert len(ctx.tables["chat"]) == before_count, "Duplicate event altered chat store count"
    assert ev2["affected_questions"] == [], "Duplicate event should report 0 affected questions"

    deduped = _dedupe_tables(load_tables(folder))
    target_org = synth_event["org"]
    target_task = synth_event["link"]
    gc.collect()
    t1 = time.perf_counter()
    if not any(r["id"] == synth_event["id"] for r in deduped["chat"]):
        deduped["chat"].append(synth_event)
    affected_qs = [q for q in questions if q["org"] == target_org and q["task"] == target_task]
    naive_recomputed = [
        json.dumps({"q": q["id"], **{g: answer_naive(q, deduped)[g] for g in GROUPS}}, allow_nan=False)
        for q in affected_qs
    ]
    naive_inc_ms = (time.perf_counter() - t1) * 1000.0

    assert entry_recomputed == naive_recomputed, "Incremental update parity mismatch vs naive baseline"

    return {
        "event_id": synth_event["id"],
        "task_id": target_task,
        "affected_count": len(ev1["affected_questions"]),
        "entry_inc_ms": entry_inc_ms,
        "naive_inc_ms": naive_inc_ms,
        "duplicate_checked": ev2["duplicate"],
        "chat_count": before_count,
    }


def main() -> int:
    cli = argparse.ArgumentParser(description="Benchmark Naive Baseline vs Indexed Entry.")
    cli.add_argument(
        "--full-naive-mem",
        action="store_true",
        help="Run full 10k naive tracemalloc pass instead of 100-question sample",
    )
    args = cli.parse_args()

    print("=== Machine Info ===", flush=True)
    print(f"OS: {platform.platform()}", flush=True)
    print(f"Machine/Arch: {platform.machine()}", flush=True)
    print(f"CPU logical count: {os.cpu_count()}", flush=True)
    print(f"Python: {sys.version.splitlines()[0]}", flush=True)
    print(
        "Timing scope: load_tables + load_questions + prepare/dedupe + answer all + json.dumps(..., allow_nan=False)",
        flush=True,
    )
    print(
        "Memory scope: isolated tracemalloc.get_traced_memory() peak in MiB with gc.collect() between runs",
        flush=True,
    )

    table_rows: list[str] = []

    for label, folder in DATASETS:
        gc.collect()
        naive_sec, naive_out = _run_naive_once(folder)
        if label == "10,000" and not args.full_naive_mem:
            naive_mib = _measure_peak_mib(_run_naive_once, folder, 100)
            naive_mem_note = " (100-Q tracemalloc sample)"
        else:
            naive_mib = _measure_peak_mib(_run_naive_once, folder)
            naive_mem_note = ""

        gc.collect()
        entry_sec, entry_out = _run_entry_once(folder)
        entry_mib = _measure_peak_mib(_run_entry_once, folder)

        assert entry_out == naive_out, f"Parity mismatch on {label} ({folder})"
        inc = _measure_one_update(folder)

        speedup = naive_sec / entry_sec if entry_sec > 0 else float("inf")
        print(f"\n=== Dataset: {label} ({len(entry_out)} questions) ===", flush=True)
        print(
            f"Parity check (entry_outputs == naive_outputs): PASS ({len(entry_out)}/{len(entry_out)})",
            flush=True,
        )
        print(
            f"Naive Baseline : {naive_sec:.4f} s | peak {naive_mib:.2f} MiB{naive_mem_note} | "
            f"1-update ({inc['affected_count']} Qs) {inc['naive_inc_ms']:.3f} ms",
            flush=True,
        )
        print(
            f"Indexed Entry  : {entry_sec:.4f} s | peak {entry_mib:.2f} MiB | "
            f"1-update ({inc['affected_count']} Qs) {inc['entry_inc_ms']:.3f} ms | "
            f"speedup={speedup:.2f}x",
            flush=True,
        )
        print(
            f"Duplicate apply_event check (id={inc['event_id']}): "
            f"duplicate={inc['duplicate_checked']}, chat_count={inc['chat_count']}",
            flush=True,
        )

        table_rows.append(
            f"| {label} | Baseline | {naive_sec:.3f} | {naive_mib:.2f}{naive_mem_note} | {inc['naive_inc_ms']:.2f} ms | /20 |"
        )
        table_rows.append(
            f"| {label} | Entry | {entry_sec:.3f} | {entry_mib:.2f} | {inc['entry_inc_ms']:.2f} ms | /20 |"
        )

    print("\n=== Markdown Table (for SUBMISSION.md) ===", flush=True)
    print(
        "| People | Approach | Total seconds | Peak memory in MiB | Time after one update | Checker points |",
        flush=True,
    )
    print("| ---: | --- | ---: | ---: | ---: | ---: |", flush=True)
    for row in table_rows:
        print(row, flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

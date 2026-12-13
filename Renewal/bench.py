"""Reproducible full-workload benchmark and parity suite for Naive Baseline vs Indexed Entry."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gc
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from typing import Any

from solve import (
    GROUPS,
    TABLES,
    _dedupe_tables,
    _record_key,
    answer,
    answer_naive,
    apply_event,
    load_questions,
    load_tables,
    prepare,
    register_questions,
)

ROOT = Path(__file__).resolve().parent
RESULTS_DIR = ROOT / "results"
CHECK_PY = ROOT / "check.py"

DATASETS: list[tuple[str, str, Path]] = [
    ("1000", "1,000", ROOT / "data" / "1000" / "renewal"),
    ("10000", "10,000", ROOT / "data" / "10000" / "renewal"),
]

_CHECKER_SCORE_RE = re.compile(r"Correct groups\s+(\d+)/(\d+)\s+\|\s+([0-9.]+/20)")
_CHECKER_COUNTS_RE = re.compile(r"(\d+)/(\d+)\s+complete\s+\|\s+(\d+)\s+missing")


def _percentile_ms(sorted_vals: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile on an already-sorted non-empty list."""
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    pos = (pct / 100.0) * (n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _lines_to_qid_map(lines: list[str]) -> dict[str, dict[str, Any]]:
    """Parse JSONL output lines into {qid: payload_dict} for order-independent parity checks."""
    out: dict[str, dict[str, Any]] = {}
    for line in lines:
        obj = json.loads(line)
        qid = obj["q"]
        if qid in out:
            raise AssertionError(f"Duplicate question ID in output: {qid}")
        out[qid] = obj
    return out


def _summarize_phase_run(
    load_ms: float,
    index_ms: float,
    query_ms: float,
    serialize_ms: float,
    total_sec: float,
    latencies_ms: list[float],
) -> dict[str, float]:
    sorted_lat = sorted(latencies_ms)
    n = len(sorted_lat)
    throughput_qps = (n / (query_ms / 1000.0)) if query_ms > 0 else 0.0
    return {
        "load_ms": round(load_ms, 4),
        "index_ms": round(index_ms, 4),
        "query_ms": round(query_ms, 4),
        "serialize_ms": round(serialize_ms, 4),
        "total_sec": round(total_sec, 6),
        "per_question_median_ms": round(statistics.median(sorted_lat), 6) if n else 0.0,
        "per_question_p95_ms": round(_percentile_ms(sorted_lat, 95.0), 6),
        "per_question_max_ms": round(sorted_lat[-1], 6) if n else 0.0,
        "throughput_qps": round(throughput_qps, 3),
    }


def _median_metrics(runs: list[dict[str, float]]) -> dict[str, float]:
    keys = list(runs[0].keys())
    return {k: statistics.median([r[k] for r in runs]) for k in keys}


def _run_naive_once(folder: Path) -> tuple[dict[str, float], list[str], dict[str, int]]:
    t_total_0 = time.perf_counter()

    t0 = time.perf_counter()
    tables = load_tables(folder)
    questions = load_questions(folder)
    load_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    deduped = _dedupe_tables(tables)
    index_ms = (time.perf_counter() - t1) * 1000.0

    latencies_ms: list[float] = []
    raw_answers: list[dict[str, Any]] = []
    t2 = time.perf_counter()
    for q in questions:
        tq0 = time.perf_counter()
        res = answer_naive(q, deduped)
        tq1 = time.perf_counter()
        latencies_ms.append((tq1 - tq0) * 1000.0)
        raw_answers.append(res)
    query_ms = (time.perf_counter() - t2) * 1000.0

    t3 = time.perf_counter()
    outputs = [
        json.dumps({"q": q["id"], **{g: res[g] for g in GROUPS}}, allow_nan=False)
        for q, res in zip(questions, raw_answers)
    ]
    serialize_ms = (time.perf_counter() - t3) * 1000.0
    total_sec = time.perf_counter() - t_total_0

    record_counts = {t: len(tables.get(t, ())) for t in TABLES}
    metrics = _summarize_phase_run(load_ms, index_ms, query_ms, serialize_ms, total_sec, latencies_ms)
    return metrics, outputs, record_counts


def _run_entry_once(folder: Path) -> tuple[dict[str, float], list[str], dict[str, int]]:
    t_total_0 = time.perf_counter()

    t0 = time.perf_counter()
    tables = load_tables(folder)
    questions = load_questions(folder)
    load_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    ctx = prepare(tables)
    register_questions(ctx, questions)
    index_ms = (time.perf_counter() - t1) * 1000.0

    latencies_ms: list[float] = []
    raw_answers: list[dict[str, Any]] = []
    t2 = time.perf_counter()
    for q in questions:
        tq0 = time.perf_counter()
        res = answer(q, ctx)
        tq1 = time.perf_counter()
        latencies_ms.append((tq1 - tq0) * 1000.0)
        raw_answers.append(res)
    query_ms = (time.perf_counter() - t2) * 1000.0

    t3 = time.perf_counter()
    outputs = [
        json.dumps({"q": q["id"], **{g: res[g] for g in GROUPS}}, allow_nan=False)
        for q, res in zip(questions, raw_answers)
    ]
    serialize_ms = (time.perf_counter() - t3) * 1000.0
    total_sec = time.perf_counter() - t_total_0

    record_counts = {t: len(tables.get(t, ())) for t in TABLES}
    metrics = _summarize_phase_run(load_ms, index_ms, query_ms, serialize_ms, total_sec, latencies_ms)
    return metrics, outputs, record_counts


def _measure_full_workload_memory(fn: Any, folder: Path) -> dict[str, Any]:
    """Measure full-workload Python-traced memory in MiB via tracemalloc (isolated from timing runs)."""
    gc.collect()
    tracemalloc.start()
    try:
        fn(folder)
        current_bytes, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    gc.collect()
    return {
        "peak_traced_mib": round(peak_bytes / (1024.0 * 1024.0), 4),
        "current_traced_mib": round(current_bytes / (1024.0 * 1024.0), 4),
        "peak_traced_bytes": peak_bytes,
        "current_traced_bytes": current_bytes,
        "scope": "full_workload",
        "label": "Python-traced memory (tracemalloc; not OS process RSS)",
    }


def _invoke_checker(size_str: str, lines: list[str]) -> dict[str, Any]:
    """Invoke check.py on fresh JSONL output via subprocess (bench.py never reads checks.jsonl)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / f"bench_{size_str}.jsonl"
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(CHECK_PY), "renewal", size_str, str(out_path)],
            capture_output=True,
            text=True,
            check=True,
        )
    stdout = proc.stdout.strip()
    m_counts = _CHECKER_COUNTS_RE.search(stdout)
    m_score = _CHECKER_SCORE_RE.search(stdout)
    if not m_counts or not m_score:
        raise RuntimeError(f"Unexpected check.py output format:\n{stdout}")
    return {
        "passed": proc.returncode == 0 and "PASS" in stdout.splitlines()[-1],
        "complete": int(m_counts.group(1)),
        "total": int(m_counts.group(2)),
        "missing": int(m_counts.group(3)),
        "correct_groups": int(m_score.group(1)),
        "total_groups": int(m_score.group(2)),
        "score": m_score.group(3),
        "stdout": stdout,
    }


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


def _measure_incremental(size_str: str, folder: Path, repeats: int) -> dict[str, Any]:
    tables = load_tables(folder)
    questions = load_questions(folder)
    q_by_id = {q["id"]: q for q in questions}

    runs: list[dict[str, float]] = []
    meta: dict[str, Any] = {}

    for run_idx in range(repeats):
        ctx = prepare(tables)
        register_questions(ctx, questions)
        synth_event = _pick_synthetic_chat_event(ctx, questions)
        synth_key = _record_key("chat", synth_event)
        assert synth_key not in ctx.seen["chat"], f"Synthetic event key already exists: {synth_key}"

        gc.collect()
        t0 = time.perf_counter()
        ev1 = apply_event(ctx, "chat", synth_event)
        t1 = time.perf_counter()
        event_insert_ms = (t1 - t0) * 1000.0

        t2 = time.perf_counter()
        entry_recomputed = [
            json.dumps({"q": qid, **{g: answer(q_by_id[qid], ctx)[g] for g in GROUPS}}, allow_nan=False)
            for qid in ev1["affected_questions"]
        ]
        t3 = time.perf_counter()
        affected_recompute_ms = (t3 - t2) * 1000.0
        incremental_total_ms = event_insert_ms + affected_recompute_ms

        before_count = len(ctx.tables["chat"])
        t4 = time.perf_counter()
        ev2 = apply_event(ctx, "chat", synth_event)
        t5 = time.perf_counter()
        duplicate_replay_ms = (t5 - t4) * 1000.0

        assert ev1["duplicate"] is False, f"Expected duplicate=False on new event, got {ev1}"
        assert ev2["duplicate"] is True, f"Expected duplicate=True on duplicate event, got {ev2}"
        assert len(ctx.tables["chat"]) == before_count, "Duplicate event altered chat store count"
        assert ev2["affected_questions"] == [], "Duplicate event should report 0 affected questions"

        # Full rebuild timing on updated tables
        updated_tables = {t: list(tables[t]) for t in TABLES}
        updated_tables["chat"].append(synth_event)
        gc.collect()
        t6 = time.perf_counter()
        ctx_full = prepare(updated_tables)
        register_questions(ctx_full, questions)
        full_outputs = [
            json.dumps({"q": q["id"], **{g: answer(q, ctx_full)[g] for g in GROUPS}}, allow_nan=False)
            for q in questions
        ]
        t7 = time.perf_counter()
        full_rebuild_ms = (t7 - t6) * 1000.0

        # Naive incremental timing (dedupe prepared upfront outside timer, matching incremental scope)
        deduped = _dedupe_tables(tables)
        target_org = synth_event["org"]
        target_room = synth_event["room"]
        target_task = synth_event["link"]
        gc.collect()
        t8 = time.perf_counter()
        if not any(
            (r["org"], r["room"], r["id"]) == (target_org, target_room, synth_event["id"])
            for r in deduped["chat"]
        ):
            deduped["chat"].append(synth_event)
        affected_qs = [q for q in questions if q["org"] == target_org and q["task"] == target_task]
        naive_recomputed = [
            json.dumps({"q": q["id"], **{g: answer_naive(q, deduped)[g] for g in GROUPS}}, allow_nan=False)
            for q in affected_qs
        ]
        t9 = time.perf_counter()
        naive_incremental_ms = (t9 - t8) * 1000.0

        # Parity assertions via {qid: payload} dicts
        entry_inc_map = _lines_to_qid_map(entry_recomputed)
        naive_inc_map = _lines_to_qid_map(naive_recomputed)
        assert entry_inc_map == naive_inc_map, (
            f"Incremental parity mismatch vs naive on {size_str} run {run_idx + 1}"
        )

        full_map = _lines_to_qid_map(full_outputs)
        entry_all_map = {
            q["id"]: {"q": q["id"], **{g: answer(q, ctx)[g] for g in GROUPS}}
            for q in questions
        }
        assert entry_all_map == full_map, (
            f"Incremental state vs full rebuild mismatch on {size_str} run {run_idx + 1}"
        )

        runs.append(
            {
                "event_insert_ms": round(event_insert_ms, 4),
                "affected_recompute_ms": round(affected_recompute_ms, 4),
                "incremental_total_ms": round(incremental_total_ms, 4),
                "full_rebuild_ms": round(full_rebuild_ms, 4),
                "naive_incremental_ms": round(naive_incremental_ms, 4),
                "duplicate_replay_ms": round(duplicate_replay_ms, 4),
            }
        )

        if run_idx == 0:
            meta = {
                "dataset": size_str,
                "event_table": "chat",
                "event_id": synth_event["id"],
                "org": target_org,
                "room": target_room,
                "task_id": target_task,
                "affected_task_count": len(ev1["affected_tasks"]),
                "affected_question_count": len(ev1["affected_questions"]),
                "total_question_count": len(questions),
                "duplicate_replay": {
                    "duplicate": ev2["duplicate"],
                    "affected_questions": ev2["affected_questions"],
                    "chat_count_before": before_count,
                    "chat_count_after": len(ctx.tables["chat"]),
                    "count_unchanged": len(ctx.tables["chat"]) == before_count,
                },
                "parity": {
                    "incremental_vs_naive_affected_exact": True,
                    "incremental_vs_full_rebuild_all_exact": True,
                },
            }

    median = _median_metrics(runs)
    median["speedup_vs_full_rebuild"] = round(
        median["full_rebuild_ms"] / median["incremental_total_ms"], 2
    )
    median["speedup_vs_naive_incremental"] = round(
        median["naive_incremental_ms"] / median["incremental_total_ms"], 2
    )

    return {
        **meta,
        "repeats": repeats,
        "median": median,
        "runs": runs,
    }


def _benchmark_dataset(
    size_str: str,
    label: str,
    folder: Path,
    entry_repeats: int,
    naive_repeats: int,
    naive_slow_threshold_sec: float = 30.0,
) -> dict[str, Any]:
    print(f"\n=== Benchmarking Dataset: {label} ({folder.relative_to(ROOT).as_posix()}) ===", flush=True)

    # 1. Naive Baseline timing runs
    naive_runs: list[dict[str, float]] = []
    naive_outputs: list[str] = []
    record_counts: dict[str, int] = {}
    actual_naive_repeats = naive_repeats
    for i in range(naive_repeats):
        gc.collect()
        m, outs, counts = _run_naive_once(folder)
        naive_runs.append(m)
        if i == 0:
            naive_outputs = outs
            record_counts = counts
        print(
            f"  Naive run {i + 1}/{naive_repeats}: {m['total_sec']:.4f} s "
            f"(load={m['load_ms']:.1f}ms, dedupe={m['index_ms']:.1f}ms, "
            f"query={m['query_ms']:.1f}ms, ser={m['serialize_ms']:.1f}ms)",
            flush=True,
        )
        if i == 0 and size_str == "10000" and m["total_sec"] > naive_slow_threshold_sec:
            actual_naive_repeats = 1
            print(
                f"  Naive 10,000 run 1 took {m['total_sec']:.2f}s > {naive_slow_threshold_sec:.0f}s; "
                "using 1 repeat as configured.",
                flush=True,
            )
            break

    # 2. Naive Baseline full-workload tracemalloc pass
    print(f"  Naive full-workload tracemalloc ({size_str})...", flush=True)
    naive_mem = _measure_full_workload_memory(_run_naive_once, folder)
    print(f"  Naive peak Python-traced memory: {naive_mem['peak_traced_mib']:.2f} MiB", flush=True)

    # 3. Indexed Entry timing runs
    entry_runs: list[dict[str, float]] = []
    entry_outputs: list[str] = []
    for i in range(entry_repeats):
        gc.collect()
        m, outs, _ = _run_entry_once(folder)
        entry_runs.append(m)
        if i == 0:
            entry_outputs = outs
        print(
            f"  Entry run {i + 1}/{entry_repeats}: {m['total_sec']:.4f} s "
            f"(load={m['load_ms']:.1f}ms, index={m['index_ms']:.1f}ms, "
            f"query={m['query_ms']:.1f}ms, ser={m['serialize_ms']:.1f}ms)",
            flush=True,
        )

    # 4. Indexed Entry full-workload tracemalloc pass
    print(f"  Entry full-workload tracemalloc ({size_str})...", flush=True)
    entry_mem = _measure_full_workload_memory(_run_entry_once, folder)
    print(f"  Entry peak Python-traced memory: {entry_mem['peak_traced_mib']:.2f} MiB", flush=True)

    # 5. Exact {qid: payload} parity check across all questions
    entry_map = _lines_to_qid_map(entry_outputs)
    naive_map = _lines_to_qid_map(naive_outputs)
    assert len(entry_map) == len(naive_map), (
        f"Question count mismatch on {label}: entry={len(entry_map)} vs naive={len(naive_map)}"
    )
    assert entry_map == naive_map, f"Parity mismatch on {label} ({folder})"
    print(f"  Parity check {{qid: payload}}: PASS ({len(entry_map)}/{len(entry_map)})", flush=True)

    # 6. Verified check.py scores on fresh outputs
    entry_check = _invoke_checker(size_str, entry_outputs)
    naive_check = _invoke_checker(size_str, naive_outputs)
    assert entry_check["passed"] and entry_check["score"] == "20.00/20", entry_check
    assert naive_check["passed"] and naive_check["score"] == "20.00/20", naive_check
    print(
        f"  check.py verification: Entry={entry_check['score']} PASS | Naive={naive_check['score']} PASS",
        flush=True,
    )

    naive_median = _median_metrics(naive_runs)
    entry_median = _median_metrics(entry_runs)
    end_to_end_speedup = (
        naive_median["total_sec"] / entry_median["total_sec"]
        if entry_median["total_sec"] > 0
        else float("inf")
    )
    query_speedup = (
        naive_median["query_ms"] / entry_median["query_ms"]
        if entry_median["query_ms"] > 0
        else float("inf")
    )

    naive_repeat_note = (
        f"{actual_naive_repeats} repeated full-workload run(s)"
        + (
            f" (stopped after run 1 > {naive_slow_threshold_sec:.0f}s threshold)"
            if size_str == "10000" and actual_naive_repeats == 1 and naive_repeats > 1
            else ""
        )
    )

    return {
        "dataset": size_str,
        "label": label,
        "folder": folder.relative_to(ROOT).as_posix(),
        "question_count": len(entry_map),
        "record_counts": record_counts,
        "total_raw_records": sum(record_counts.values()),
        "parity": {
            "exact_match": True,
            "matched_questions": len(entry_map),
            "total_questions": len(entry_map),
            "comparison_method": "dict[qid, payload]",
        },
        "checker": {
            "command": f"python check.py renewal {size_str} <fresh_output.jsonl>",
            "entry": entry_check,
            "naive": naive_check,
        },
        "baseline": {
            "approach": "Naive Baseline (_dedupe_tables + answer_naive)",
            "repeats": actual_naive_repeats,
            "repeat_note": naive_repeat_note,
            "median": {k: round(v, 6) for k, v in naive_median.items()},
            "runs": naive_runs,
            "memory": naive_mem,
        },
        "entry": {
            "approach": "Indexed Entry (prepare + register_questions + answer)",
            "repeats": entry_repeats,
            "repeat_note": f"{entry_repeats} repeated full-workload runs",
            "median": {k: round(v, 6) for k, v in entry_median.items()},
            "runs": entry_runs,
            "memory": entry_mem,
        },
        "comparison": {
            "end_to_end_speedup": round(end_to_end_speedup, 2),
            "query_speedup": round(query_speedup, 2),
            "memory_ratio_entry_over_naive": round(
                entry_mem["peak_traced_mib"] / naive_mem["peak_traced_mib"], 3
            ),
        },
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main() -> int:
    cli = argparse.ArgumentParser(
        description="Full-workload reproducible benchmark suite for Renewal Naive vs Indexed Entry."
    )
    cli.add_argument("--entry-repeats", type=int, default=3, help="Repeats for Entry (default: 3)")
    cli.add_argument("--naive-1k-repeats", type=int, default=3, help="Repeats for Naive 1,000 (default: 3)")
    cli.add_argument(
        "--naive-10k-repeats",
        type=int,
        default=3,
        help="Max repeats for Naive 10,000 (automatically caps at 1 if run 1 exceeds 30s; default: 3)",
    )
    cli.add_argument("--inc-repeats", type=int, default=3, help="Repeats for incremental benchmark (default: 3)")
    args = cli.parse_args()

    env_info: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python_version": sys.version.splitlines()[0],
        "python_implementation": platform.python_implementation(),
        "os_platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_logical_count": os.cpu_count(),
        "dependencies": "Python standard library only (zero third-party packages, zero network)",
        "timing_methodology": {
            "timer": "time.perf_counter()",
            "phases": [
                "load_ms: load_tables + load_questions",
                "index_ms: prepare + register_questions (Entry) | _dedupe_tables (Naive)",
                "query_ms: answering all questions with per-question latencies (median, p95, max, throughput_qps)",
                "serialize_ms: json.dumps(..., allow_nan=False)",
                "total_sec: end-to-end wall time across all phases",
            ],
            "repeats": {
                "entry_1000": args.entry_repeats,
                "naive_1000": args.naive_1k_repeats,
                "entry_10000": args.entry_repeats,
                "naive_10000": args.naive_10k_repeats,
                "incremental": args.inc_repeats,
            },
        },
        "memory_methodology": {
            "profiler": "tracemalloc.start() / tracemalloc.get_traced_memory() / tracemalloc.stop()",
            "isolation": "gc.collect() before and after isolated full-workload run; timing runs kept separate from tracemalloc runs",
            "scope": "Full workload (all tables + all questions) for both Entry and Naive at 1,000 and 10,000 (no partial sample)",
            "metric_label": (
                "Python-traced peak memory in MiB via stdlib tracemalloc (measures Python allocator overhead "
                "including tracemalloc trace blocks during the isolated memory pass; OS process RSS is not "
                "measured since third-party psutil is excluded)"
            ),
        },
    }

    print("=== Benchmark Environment ===", flush=True)
    print(f"OS: {env_info['os_platform']}", flush=True)
    print(f"Machine/Arch: {env_info['machine']} ({env_info['processor']})", flush=True)
    print(f"CPU logical count: {env_info['cpu_logical_count']}", flush=True)
    print(f"Python: {env_info['python_version']}", flush=True)
    print("Memory metric: Python-traced peak (tracemalloc, full workload, isolated; not OS RSS)", flush=True)

    bench_results: dict[str, dict[str, Any]] = {}
    incremental_results: dict[str, dict[str, Any]] = {}

    for size_str, label, folder in DATASETS:
        naive_rep = args.naive_1k_repeats if size_str == "1000" else args.naive_10k_repeats
        bench_results[size_str] = _benchmark_dataset(
            size_str=size_str,
            label=label,
            folder=folder,
            entry_repeats=args.entry_repeats,
            naive_repeats=naive_rep,
        )
        incremental_results[size_str] = _measure_incremental(
            size_str=size_str,
            folder=folder,
            repeats=args.inc_repeats,
        )

    # Record actual executed repeat counts and save structured JSON artifacts
    env_info["timing_methodology"]["repeats"]["naive_10000"] = bench_results["10000"]["baseline"]["repeats"]
    _write_json(RESULTS_DIR / "benchmark_environment.json", env_info)
    _write_json(RESULTS_DIR / "benchmark_1000.json", bench_results["1000"])
    _write_json(RESULTS_DIR / "benchmark_10000.json", bench_results["10000"])
    _write_json(
        RESULTS_DIR / "incremental_benchmark.json",
        {
            "timestamp_utc": env_info["timestamp_utc"],
            "repeats": args.inc_repeats,
            "datasets": incremental_results,
        },
    )

    # Print clean Markdown summary tables
    print("\n=== Full-Workload Summary ===", flush=True)
    print(
        "| People | Approach | Repeats | Load (ms) | Index (ms) | Query (ms) | Serialize (ms) | Total (s) | Q p50 (ms) | Q p95 (ms) | QPS | Peak Traced (MiB) | Checker |",
        flush=True,
    )
    print(
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        flush=True,
    )
    for size_str in ("1000", "10000"):
        b = bench_results[size_str]
        for role_key, role_name in (("baseline", "Baseline"), ("entry", "Entry")):
            r = b[role_key]
            m = r["median"]
            mem = r["memory"]["peak_traced_mib"]
            chk = b["checker"]["naive" if role_key == "baseline" else "entry"]["score"]
            print(
                f"| {b['label']} | {role_name} | {r['repeats']} | "
                f"{m['load_ms']:.2f} | {m['index_ms']:.2f} | {m['query_ms']:.2f} | {m['serialize_ms']:.2f} | "
                f"{m['total_sec']:.3f} | {m['per_question_median_ms']:.4f} | {m['per_question_p95_ms']:.4f} | "
                f"{m['throughput_qps']:.1f} | {mem:.2f} | {chk} |",
                flush=True,
            )

    print("\n=== Incremental Event Processing Summary ===", flush=True)
    print(
        "| People | Affected Qs | Insert (ms) | Recompute (ms) | Inc Total (ms) | Full Rebuild (ms) | Naive Inc (ms) | Dup Replay (ms) | Speedup vs Rebuild |",
        flush=True,
    )
    print(
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        flush=True,
    )
    for size_str, label, _ in DATASETS:
        inc = incremental_results[size_str]
        m = inc["median"]
        print(
            f"| {label} | {inc['affected_question_count']}/{inc['total_question_count']} | "
            f"{m['event_insert_ms']:.4f} | {m['affected_recompute_ms']:.4f} | {m['incremental_total_ms']:.4f} | "
            f"{m['full_rebuild_ms']:.2f} | {m['naive_incremental_ms']:.2f} | {m['duplicate_replay_ms']:.4f} | "
            f"{m['speedup_vs_full_rebuild']:.1f}x |",
            flush=True,
        )

    print(f"\nSaved artifacts to: {RESULTS_DIR.relative_to(ROOT).as_posix()}/", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Team submission · Are the 12 buses booked?

**Team** __________   **Members** __________

## How to reproduce the result

- **Runtime & Dependencies:** Python 3.9+ standard library only (tested on Python `3.12.10`, Windows 11 `10.0.26300` AMD64, 12 logical CPUs). Zero external dependencies, no setup/install step required.
- **External Models, Services & Cost:** None. Zero network calls, zero LLM/API cost.
- **Fresh Folder Command:**
  ```powershell
  python solve.py <folder> > out.jsonl
  ```
  *(Use `python3 solve.py <folder> > out.jsonl` on POSIX.)*
- **Included Outputs & Checker Results (`check.py`):**
  - `pilot.jsonl` (1,000-person dataset): `121/121 complete | 0 missing | Correct groups 605/605 | 20.00/20 | PASS`
  - `rollout.jsonl` (10,000-person dataset): `1201/1201 complete | 0 missing | Correct groups 6005/6005 | 20.00/20 | PASS`

## One decision in plain English

- **Question (`x29e267e6f08b` at `2026-12-14T16:12+05:30`):** Viewer Leena Das (`xaa10b75e30fd`) asked for the booking, pricing, policy/approval, and reminder/next-action status on task `x79d7179279ab`.
- **Answer:**
  - **Booking & Cutoff:** Not booked yet (`overdue`, no `HOLD` receipt, `request_hold`). Task owner: Arjun Mehta (`x3a55a8c76652`). Agreement `xe0bab9171b00` covers Lot `PN-N12` with desk `pune.nights@copperleaf.example` and cutoff `2026-12-14T17:00+05:30`.
  - **Pricing & Quote:** Original rate INR 4,800,000/yr; current rate INR 5,280,000/yr with signed rider `xf193cf1f065f`. Quote `xd45d4a1e193d` (via mail `x644f190f879f`) proposes INR 5,808,000/yr—an increase of INR 528,000/yr (`1,000` bps)—and year-one total INR 5,928,000.
  - **Policy, Chat & Reminder:** Under policy `xd08f8b22adbc`, `over_limit=true` and `cleared=false`. VP chat `xec21a9c1ba3a` gives `paused=false`. Simulated reminder outcome is `keep` at `2026-12-14T15:15+05:30` (`ledger=x414554e45b39`).
- **Rejected Evidence:**
  - Amendment `xe6e09bfb391c`: effective `2027-01-01T01:20+05:30`, strictly after the question timestamp (`2026-12-14T16:12+05:30`).
  - Amendment `x2b8877701fcd`: status is `draft` (not signed).
  - Amendment `x751fa1968344`: superseded in series `B`.
- **Duplicate Replay & Incremental Update (`agent.py --replay` on chat `x1025a8b11c17`):**
  - Replaying duplicate chat event `x1025a8b11c17` is idempotent: store count stayed `165` (`duplicate=True`, single stored copy), producing identical re-evaluation across all 7 stops.
- **Access Control & Privacy:**
  - Revoked viewer `xae53c8ef8e92` on question `x1c2d4486a21a` (`16:12 IST`) receives `null` for all 5 output groups and `ACCESS DENIED — no task details revealed.`
  - The prepared supplier draft contains only capacity-hold wording for Schedule `PN-N12` (no INR prices, bps, limits, approvals, or internal notes).

## Performance

- **Machine:** Windows 11 (`10.0.26300`), AMD64, 12 logical CPUs, Python `3.12.10`.
- **Baseline vs. Entry:** `Baseline` (`answer_naive` in `solve.py`) deduplicates tables and scans records linearly per question; `Entry` (`prepare` + `register_questions` + `answer` in `solve.py`) builds `(org, room)` and `(org, task)` inverted indices once and tracks `affected_questions` per task.
- **Measurement Methodology (`bench.py`):**
  - **Timing:** `time.perf_counter()` over the full run: `load_tables + load_questions + prepare/dedupe + answer all + json.dumps(..., allow_nan=False)`.
  - **Memory:** isolated `tracemalloc.get_traced_memory()` peak in MiB with `gc.collect()` between runs.

| People | Approach | Total seconds | Peak memory in MiB | Time after one update | Checker points |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | Baseline | 1.728 | 2.78 | 43.03 ms | 20.00/20 |
| 1,000 | Entry | 0.100 | 3.65 | 3.63 ms | 20.00/20 |
| 10,000 | Baseline | 82.400 | 25.76 (100-Q tracemalloc sample) | 146.33 ms | — |
| 10,000 | Entry | 0.485 | 36.55 | 1.03 ms | 20.00/20 |

- **Notes:**
  - Baseline on 10,000 people achieved exact output parity (`1201/1201`) with Entry (`20.00/20` on `check.py`); its peak memory was measured via a 100-question `tracemalloc` sample (marked `—` in the checker column for the sampled memory run).
  - **Speedups:** `17.28x` at 1,000 people and `169.94x` at 10,000 people.
- **Records Re-Read After a Change:**
  - After `apply_event`, only the new record is indexed into its `(org, room)` bucket(s) and only `affected_questions` for that task are re-answered (6 questions in the benchmark update); zero disk re-reads, zero cross-task recomputation.
- **What Still Needs Human Judgement:**
  - Approving or granting price exceptions, deciding whether to send the prepared capacity-hold draft, and escalating missed cut-offs. No mail, orders, or real reminders are ever sent.

# Team submission · Are the 12 buses booked?

**Team** __________   **Members** __________

## How to reproduce the result

- **Runtime & Dependencies:** Python 3.9+ standard library only (tested on `CPython 3.12.10`, `Windows-11-10.0.26300-SP0`, `AMD64`, 12 logical CPUs). Zero external packages, zero setup/install step.
- **External Models, Services & Cost:** None. Zero network calls, zero LLM/API cost, 100% deterministic local execution.
- **Fresh Folder Command (UTF-8 JSONL):**
  ```powershell
  python solve.py <folder> -o out.jsonl
  ```
  *(Pass `-o` / `--output` so output is always written as strict UTF-8 with `\n` line endings—avoiding Windows PowerShell `>` redirection UTF-16 LE BOM issues. Standard output mode `python solve.py <folder>` is also supported; use `python3` on POSIX.)*
- **Official Pilot & Rollout Reproduction:**
  ```powershell
  python solve.py data/1000/renewal -o pilot.jsonl
  python check.py renewal 1000 pilot.jsonl

  python solve.py data/10000/renewal -o rollout.jsonl
  python check.py renewal 10000 rollout.jsonl
  ```
- **Included Outputs & Verified Official Checker Results (`check.py`):**
  - **Pilot (`pilot.jsonl`, 1,000-person dataset):** `121/121 complete | 0 missing | Correct groups 605/605 | 20.00/20 | PASS`
  - **Rollout (`rollout.jsonl`, 10,000-person dataset):** `1201/1201 complete | 0 missing | Correct groups 6005/6005 | 20.00/20 | PASS`
  - **Combined Score:** `1,322/1,322` questions, `6,610/6,610` decision groups, **`40.00/40 PASS`**.
- **Automated Tests & CI Workflow:**
  - Local `unittest` suite (`python -m unittest discover -s Renewal/tests -v` from repo root): **`67/67 PASS`** across 12 test modules covering parsing, temporal boundaries, access control, agreement/price/approval/follow-up/reminder rules, cross-org isolation, atomic `apply_event()`, duplicate/conflict detection, solver parity, and CLI integration.
  - Continuous verification workflow in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs `unittest`, regenerates pilot/rollout outputs, runs `check.py`, verifies byte-for-byte deterministic repeatability and indexed-vs-naive parity (`diff -u`), and runs the `agent.py --demo-all` smoke check across Python `3.9`–`3.12`.

---

## Solution architecture & engineering guarantees

### 1. Decision-processing pipeline (`solve.py`)
1. **Input Ingestion & Validation (`_stage_record`):** Validates required fields, types, and timezone-aware ISO-8601 timestamps before touching `Context`. `parse_ts_sec()` rejects naive timestamps (`tzinfo is None`) with `ValueError` and converts all timestamps (`Z` and numeric offsets) to integer UTC epoch seconds (`int(dt.timestamp())`), guaranteeing timezone-equivalence invariance (`+00:00`, `Z`, `+05:30`).
2. **Composite `(org, [room,] id)` Indexing (`prepare`, `_index_record`):**
   - `staff` and `tasks` are keyed by `(org, id)`; all room-scoped tables (`access`, `documents`, `mail`, `handoffs`, `reminders`, `chat`, `signoffs`) are keyed by `(org, room, id)`.
   - Both pilot (`1,000`) and rollout (`10,000`) contain active cross-org collisions where org `ZZ` reuses all `20` / `200` `TW` task rooms and `10` / `100` `TW` staff IDs/emails. Composite keying isolates every lookup bucket (`by_room`, `access_by_room_viewer`, `agreements_by_docket`, `docs_by_parent`, `quotes_by_parent_lot`, `mail_by_doc`, `mail_by_to`, `handoffs_by_task`, `reminders_by_task`, `chat_by_task_writer`, `signoffs_by_quote_by`, `staff_by_id`, `staff_by_email`, `tasks_by_key`) by `org` and `room`.
   - Bucket entries store `(at_sec, 0, id, rec)` (and `(revision, at_sec, id, rec)` for issued quotations), sorted once in `prepare()` and maintained via `bisect.insort()` on live events for $O(\log N)$ temporal upper-bound slicing (`<= q_at`) and deterministic tie-breaking by record `id`.
3. **Five-Group Decision Evaluation (`answer`):**
   - **Task Existence & Access Gate:** Verifies `task_at <= q_at` and that the latest `access` record at `<= q_at` for `(org, room, viewer)` is `"grant"`; otherwise returns all-`null` across all 5 groups (`agreement`, `price`, `approval`, `followup`, `next`).
   - **Agreement & Riders:** Resolves signed agreement via task `source` or matching `docket`; computes `original` and `current` annualized rates (`month * 12 + year`, keeping the latest signed effective amendment per `series` at `at <= q_at` and `effective <= q_at`).
   - **Price & Provenance:** Selects the highest-`revision` (tie-broken by `at`, `id`) `issued` quotation for the agreement's `parent` and `lot` with `at <= q_at`, `effective <= q_at`, non-expired `access_ends` (`q_at < access_ends`), and at least one `received` email at `<= q_at` from the agreement's authorized `supplier_sender`; computes integer `bps` using round-half-away-from-zero (`_round_bps`) and `year_one = annual + mobilisation`.
   - **Approval & VP Chat Control:** Evaluates latest room `policy` at `<= q_at` against `max_bps` and `year_one_limit`; checks VP and finance signoffs for the active quote and latest VP `chat` (`link == task_id`) for `pause` / `resume` state.
   - **Follow-up & Next Action:** Uses $O(\log H)$ `bisect_right` (`then_owner(m_at)`) over accepted handoffs sorted by `(at_sec, id)` to validate `delivered` `HOLD <lot> / ` emails sent to `desk` in `[task_at, cutoff_sec)` by the owner-at-send-time or an org `lead`. Computes `action` (`closed > escalate > pause_contact > review_price > request_hold`) and `reminder` (`cancel` / `none` / `create` / `keep` / `replace`).

### 2. Incremental event processing, idempotency & atomic safety (`apply_event`)
- **Two-Phase Validate-Then-Commit:** `_stage_record()` validates schema, required fields, numeric types, and timestamps locally before mutating `ctx.seen`, `ctx.records_by_key`, `ctx.tables`, or any index bucket. Invalid events raise `ValueError` with zero partial state mutation.
- **Duplicate vs. Conflict Handling:** Incoming records are compared against `ctx.records_by_key[table][dkey]`. An exact payload match returns `{"duplicate": True, "conflict": False, "affected_tasks": [], "affected_questions": []}` idempotently with zero table growth. A differing payload under the same composite key raises `ValueError` without mutating state.
- **Minimal Invalidation Scope:** `tasks`, `handoffs`, `reminders`, and linked `chat` invalidate only the linked `task_id`; room-scoped tables (`access`, `documents`, `mail`, `policy`, `signoffs`) invalidate only `ctx.tasks_by_room[(org, room)]`; `staff` invalidates `ctx.tasks_by_org[org]`. Only `ctx.questions_by_task[(org, tid)]` for affected tasks are returned for recomputation.

### 3. Access-control & zero-leak guarantees (`solve.py` & `agent.py`)
- Revoked/unauthorized viewers receive all-`null` JSON (`{"q": ..., "agreement": null, "price": null, "approval": null, "followup": null, "next": null}`) and a redacted explanation (`Access denied or unauthorized for viewer ... No task details disclosed.`) with zero task, room, agreement, price, or staff disclosure.
- Simulated supplier drafts in `agent.py` are emitted only when `action == "request_hold"` and contain strictly capacity-hold wording (`HOLD <lot> / ...`), enforced by `_assert_safe_supplier_draft()` using `\b...\b` word-boundary regexes (`FORBIDDEN_DRAFT_WORDS`), `%` / currency / `/yr` patterns, and exact monetary-value leak assertions.

---

## One decision in plain English

- **Question (`x29e267e6f08b` at `2026-12-14T16:12+05:30`):** Viewer Leena Das (`xaa10b75e30fd`) asked for the booking, pricing, policy/approval, and reminder/next-action status on task `x79d7179279ab`.
- **Answer:**
  - **Booking & Cutoff:** Not booked yet (`overdue`, no `HOLD` receipt, `request_hold`). Task owner: Arjun Mehta (`x3a55a8c76652`). Agreement `xe0bab9171b00` covers Lot `PN-N12` with desk `pune.nights@copperleaf.example` and cutoff `2026-12-14T17:00+05:30`.
  - **Pricing & Quote:** Original rate INR 4,800,000/yr; current rate INR 5,280,000/yr with signed rider `xf193cf1f065f`. Quote `xd45d4a1e193d` (via mail `x644f190f879f`) proposes INR 5,808,000/yr—an increase of INR 528,000/yr (`1,000` bps)—and year-one total INR 5,928,000.
  - **Policy, Chat & Reminder:** Under policy `xd08f8b22adbc`, `over_limit=true` and `cleared=false`. VP chat `xec21a9c1ba3a` gives `paused=false`. Simulated reminder outcome is `keep` at `2026-12-14T15:15+05:30` (`ledger=x414554e45b39`).
- **Rejected Evidence (`explain_question` multi-category trace at `<= 16:12+05:30`):**
  - **Amendments:** `xe6e09bfb391c` (effective `2027-01-01T01:20+05:30`, after question time), `x2b8877701fcd` (`status=draft`), `x751fa1968344` (superseded in series `B`).
  - **Other Categories:** Non-selected quotations, out-of-window/unauthorized reservation mails, non-accepted handoffs, non-qualifying signoffs, and non-VP/unlinked chats are tracked with per-category caps (`<= 3` per category) so amendments never crowd out other evidence types.
- **Duplicate Replay & Live-Change Demo (`agent.py`):**
  - **Duplicate Replay (`--replay` on chat `x1025a8b11c17`):** Replaying twice returns `duplicate=True`, `affected_questions=0`, unchanged store count (`165 -> 165`), and identical answers across all 7 stops.
  - **Live-Change (`--live-change` on task `x79d7179279ab`):** Injecting VP pause chat `xdemo_pause_x79d7179279ab` at `16:12+05:30` immediately shifts `approval.paused: False -> True` and `next.action: 'request_hold' -> 'pause_contact'` (suppressing the supplier draft) across all `7` affected task questions, and subsequent duplicate replay remains strictly idempotent (`166 -> 166`).
- **Access Control & Privacy (`x1c2d4486a21a`):**
  - Revoked viewer `xae53c8ef8e92` at `16:12+05:30` receives `null` for all 5 output groups and `Access denied or unauthorized for viewer xae53c8ef8e92 in org TW. No task details disclosed.`
  - Prepared supplier draft on authorized open stop `x29e267e6f08b` contains only capacity-hold wording for Schedule `PN-N12` (zero INR prices, bps, limits, approvals, or internal notes).
- **Judge Demo Walkthrough:** See [`docs/DEMO_GUIDE.md`](docs/DEMO_GUIDE.md) for step-by-step commands (`python agent.py data/1000/renewal --task x79d7179279ab --demo-all`).

---

## Performance

- **Environment ([`results/benchmark_environment.json`](results/benchmark_environment.json)):**
  - OS: `Windows-11-10.0.26300-SP0` (`AMD64`), CPU: `Intel64 Family 6 Model 154 Stepping 3, GenuineIntel` (`12` logical CPUs)
  - Runtime: `CPython 3.12.10`, Python standard library only (zero third-party packages, zero network)
- **Baseline vs. Entry:**
  - `Baseline`: `_dedupe_tables + answer_naive` in `solve.py` (deduplicates tables, scans records linearly per question).
  - `Entry`: `prepare + register_questions + answer` in `solve.py` (builds `(org, room)` / `(org, task)` inverted indices once and tracks `affected_questions` per task).
- **Measurement Methodology (`bench.py`):**
  - **Timing:** `3` repeated full-workload runs per configuration (`1,000` and `10,000` for both Baseline and Entry) using `time.perf_counter()` across `Load`, `Index`, `Query`, `Serialize` (`json.dumps(..., allow_nan=False)`), and `Total`, reporting median values, per-question `p50`/`p95` latencies, and query throughput (`Q/s`).
  - **Memory:** Isolated full-workload `tracemalloc.get_traced_memory()` peak in MiB with `gc.collect()` before and after each run (separate from timing runs so `tracemalloc` overhead never distorts wall times). *Note: This measures Python-traced allocator memory (`tracemalloc`), not OS process RSS, because third-party `psutil` is excluded under the stdlib-only constraint.*

### Full-workload benchmark summary (3-run medians; [`results/benchmark_1000.json`](results/benchmark_1000.json), [`results/benchmark_10000.json`](results/benchmark_10000.json))

| People | Approach | Load (ms) | Index (ms) | Query (ms) | Serialize (ms) | Total (s) | Per-Q p50 / p95 (ms) | Query Q/s | Peak traced memory (MiB) | Checker (`check.py`) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| 1,000 | Baseline | 45.27 | 1.44 | 58.61 | 0.92 | 0.0991 | 0.5014 / 1.0232 | 2,064.42 | 2.97 | 20.00/20 (`605/605` PASS) |
| 1,000 | Entry | 16.51 | 12.37 | 3.02 | 0.87 | 0.0326 | 0.0273 / 0.0384 | 40,005.29 | 4.04 | 20.00/20 (`605/605` PASS) |
| 10,000 | Baseline | 94.95 | 8.82 | 9,108.29 | 10.16 | 9.2255 | 5.2352 / 21.6470 | 131.86 | 28.74 | 20.00/20 (`6,005/6,005` PASS) |
| 10,000 | Entry | 86.43 | 163.81 | 122.66 | 15.49 | 0.4151 | 0.0546 / 0.2506 | 9,791.58 | 40.58 | 20.00/20 (`6,005/6,005` PASS) |

- **Individual Run Total Times (s):**
  - `1,000` Baseline: `0.2924`, `0.0991`, `0.0701` | `1,000` Entry: `0.0880`, `0.0326`, `0.0238`
  - `10,000` Baseline: `9.2255`, `9.2207`, `10.6913` | `10,000` Entry: `0.4151`, `0.2745`, `0.4766`
- **Speedups & Memory Overhead:**
  - `1,000` people: **`3.04x`** end-to-end speedup, **`19.38x`** query-phase speedup (`1.36x` traced memory ratio).
  - `10,000` people: **`22.23x`** end-to-end speedup, **`74.26x`** query-phase speedup (`1.412x` traced memory ratio).
  - Exact full-workload parity (`121/121` and `1,201/1,201`) verified between Baseline and Entry.

### Incremental live update vs. full rebuild (3-run medians; [`results/incremental_benchmark.json`](results/incremental_benchmark.json))

Synthetic live `chat` event (`bench_synth_chat_*`) affecting `1` task and `6` questions:

| People | Affected / Total Qs | Event insert (ms) | Recompute affected (ms) | Incremental total (ms) | Naive incremental (ms) | Full rebuild (ms) | Speedup vs. full rebuild | Speedup vs. naive | Duplicate replay (ms) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 6 / 121 | 0.0543 | 1.0244 | 1.0765 | 21.2616 | 40.1771 | **37.32x** | **19.75x** | 0.0052 |
| 10,000 | 6 / 1,201 | 0.0600 | 1.1130 | 1.1774 | 170.4651 | 576.7238 | **489.83x** | **144.78x** | 0.0059 |

- **Records Re-Read After a Change:** Zero disk re-reads, zero cross-task recomputation. Only the new record is inserted into its `(org, room)` / `(org, task)` index bucket(s) and only `affected_questions` (`6` of `1,201` at 10k) are re-answered, with exact parity verified against both full `prepare()` rebuild across all questions and naive recomputation.

---

## Known limitations, trade-offs & human judgement

- **Remote GitHub Actions execution:** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) is validated locally via `yaml.safe_load` and its constituent commands pass locally, but remote execution on GitHub's `ubuntu-latest` runners occurs only upon pushing to GitHub.
- **OS RSS vs. Python-traced memory:** Keeping zero third-party dependencies (`psutil` excluded) means memory is measured via stdlib `tracemalloc` (Python-allocated heap peak) rather than OS process RSS.
- **Same-timestamp handoff tie-breaking:** When multiple `accepted` handoffs share the exact same second `at`, `solve.py` orders deterministically by `(at_sec, id)` so `then_owner()` is reproducible across runs, assuming `id` ordering is the intended tie-breaker when sub-second ordering is absent.
- **What still needs human judgement:** Approving or granting price exceptions, deciding whether to send the prepared capacity-hold draft, and escalating missed cut-offs. No mail, orders, or real reminders are ever sent.

# Team submission · Are the 12 buses booked?

**Team** .Dev   **Members** Siva Panyam (solo)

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
  - Local stdlib `unittest` suite (`python -m unittest discover -s Renewal/tests -v` from repo root): **`83/83 PASS`** across 14 test modules covering parsing, temporal boundaries, access control, agreement/price/approval/follow-up/reminder rules, cross-org isolation, atomic `apply_event()`, duplicate/conflict detection, `utf-8-sig` BOM & `--tolerant` quarantine mode, business-rule invariance (shuffled records, duplicates, equivalent timezones, poisoned `ZZ` clones, missing `checks.jsonl`), solver parity (full 1,201-question rollout parity verified via `RENEWAL_FULL_PARITY=1`), and CLI integration.
  - Optional isolated UI test suite (`python -m unittest Renewal/tests_ui/test_dashboard_adapter.py -v`): **`15/15 PASS`** (requires optional `Renewal/requirements-ui.txt`, isolated from stdlib-only `Renewal/tests/` `83/83 PASS`).
  - **Optional Interactive Dashboard ([`docs/DASHBOARD_GUIDE.md`](docs/DASHBOARD_GUIDE.md)):**
    ```bash
    pip install -r Renewal/requirements-ui.txt
    python -m streamlit run Renewal/dashboard.py
    ```
  - **Checker Isolation (`checks.jsonl`):** `solve.py`, `agent.py`, and `bench.py` only load the 10 domain tables and `questions.jsonl`—`checks.jsonl` is never read by the solver. Verified by `test_fresh_folder_without_checks_jsonl_matches_reference_outputs` in [`tests/test_business_rules_matrix.py`](tests/test_business_rules_matrix.py), which copies `data/1000/renewal` and `data/10000/renewal` into temp folders omitting `checks.jsonl` and verifies byte-for-byte equality with `pilot.jsonl` and `rollout.jsonl`.
  - Continuous verification workflow in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on `ubuntu-24.04` across Python `3.9`–`3.12` (`verify` job with `RENEWAL_FULL_PARITY=1` enabled on Python `3.12` plus deterministic repeatability, indexed-vs-naive parity, `check.py`, and `agent.py --demo-all` smoke check) and a separate `frontend-smoke` job on Python `3.12` (installing `Renewal/requirements-ui.txt` and running `Renewal/tests_ui/test_dashboard_adapter.py`). Remote core CI **PASSED** across Python `3.9`, `3.10`, `3.11`, and `3.12` for commit `559bc5f1d0786739510d9a47f2c9082afb1bd4ce` ([run 49085571438](https://github.com/SivaPanyam/Renewal/actions/runs/49085571438)); subsequent UI and documentation commits require a fresh CI run on push.

---

## Solution architecture & engineering guarantees

### 1. Decision-processing pipeline (`solve.py`)
1. **Input Ingestion, BOM Handling & Validation (`_read_jsonl_checked`, `_stage_record`):**
   - `_read_jsonl_checked()` reads all input JSONL files with `utf-8-sig` (line 1 BOM-aware in `--tolerant` mode; full `utf-8-sig` in strict mode) while `-o` / `--output` always emits strict BOM-free UTF-8 with `\n` line endings.
   - `_stage_record()` validates required fields, types, and timezone-aware ISO-8601 timestamps before touching `Context`. `parse_ts_sec()` rejects naive timestamps (`tzinfo is None`) with `ValueError` and converts all timestamps (`Z` and numeric offsets) to integer UTC epoch seconds (`int(dt.timestamp())`), guaranteeing timezone-equivalence invariance (`+00:00`, `Z`, `+05:30`).
   - **Strict vs. `--tolerant` Fail-Closed Quarantine (Phase 10):** Default strict mode raises immediately on malformed JSON, bad UTF-8, invalid fields, or conflicting duplicates. Passing `--tolerant` (`strict=False` in `load_tables()`, `load_questions()`, `prepare()`, `apply_event()`, and CLI) quarantines malformed/conflicting inputs instead of aborting or serving stale/partial state:
     - Raw decode/JSON/non-dict errors in any table line set `fail_closed_global = True`, returning all-`null` groups across all questions.
     - Parsed validation or conflicting-duplicate errors fail-close only the affected scope (`(org, task)` for `tasks`/`handoffs`/`reminders`/linked `chat`, `(org, room)` for room-scoped records, or `org` for `staff`/unscoped records).
     - Quarantine entries and stderr diagnostics pass through `_scrub_text()` and `_safe_raw_preview()` (`<= 120` chars, redacting email addresses, `INR` amounts, and sensitive JSON field values).
     - At the CLI row loop (`format_answer_row()` single-call formatting), `--tolerant` isolates per-question evaluation exceptions by emitting all-`null` groups for that `qid` and scrubbing stderr output, symmetric across indexed and `--naive` modes.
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
- **Conservative Scoped Invalidation:** `tasks`, `handoffs`, `reminders`, and linked `chat` invalidate only the linked `task_id`; room-scoped tables (`access`, `documents`, `mail`, `policy`, `signoffs`) invalidate only `ctx.tasks_by_room[(org, room)]`; `staff` invalidates `ctx.tasks_by_org[org]`. Only `ctx.questions_by_task[(org, tid)]` for affected tasks are returned for recomputation.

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
  - **Live-Change VP Pause & Resume (`--live-change` on task `x79d7179279ab`):** Injecting VP pause chat `xdemo_pause_x79d7179279ab` at `16:11+05:30` immediately shifts `approval.paused: False -> True` and `next.action: 'request_hold' -> 'pause_contact'` (suppressing the supplier draft) across all `7` affected task questions with idempotent duplicate replay (`166 -> 166`); injecting subsequent VP resume chat `xdemo_resume_x79d7179279ab` at `16:12+05:30` shifts `approval.paused: True -> False` and `next.action: 'pause_contact' -> 'request_hold'` (restoring the safe capacity-only draft) with idempotent replay (`167 -> 167`). All `4/4` generated drafts (3 walkthrough stops + 1 live VP resume restoration) pass `_assert_safe_supplier_draft()`.
- **Access Control & Privacy (`x1c2d4486a21a`):**
  - Revoked viewer `xae53c8ef8e92` at `16:12+05:30` receives `null` for all 5 output groups and `Access denied or unauthorized for viewer xae53c8ef8e92 in org TW. No task details disclosed.`
  - Prepared supplier draft on authorized open stop `x29e267e6f08b` contains only capacity-hold wording for Schedule `PN-N12` (zero INR prices, bps, limits, approvals, or internal notes).
- **Judge Demo Walkthrough:** See [`docs/DEMO_GUIDE.md`](docs/DEMO_GUIDE.md) for step-by-step commands (`python agent.py data/1000/renewal --task x79d7179279ab --demo-all`).

---

## Performance

- **Environment ([`results/benchmark_environment.json`](results/benchmark_environment.json), snapshot `timestamp_utc: 2026-12-13T07:57:19Z`):**
  - OS: `Windows-11-10.0.26300-SP0` (`AMD64`), CPU: `Intel64 Family 6 Model 154 Stepping 3, GenuineIntel` (`12` logical CPUs)
  - Runtime: `CPython 3.12.10`, Python standard library only (zero third-party packages, zero network)
  - *Snapshot note:* All tabulated values below correspond to the committed `Renewal/results/*.json` snapshot recorded at `2026-12-13T07:57:19Z` (`benchmark_1000.json`, `benchmark_10000.json`, `benchmark_environment.json`, `incremental_benchmark.json`). Re-running `python Renewal/bench.py` updates `Renewal/results/*.json` with fresh wall-clock measurements and `timestamp_utc` under current machine load.
- **Baseline vs. Entry:**
  - `Baseline`: `_dedupe_tables + answer_naive` in `solve.py` (deduplicates tables, scans records linearly per question).
  - `Entry`: `prepare + register_questions + answer` in `solve.py` (builds `(org, room)` / `(org, task)` inverted indices once and tracks `affected_questions` per task).
- **Measurement Methodology (`bench.py`, Phase 12):**
  - **Timing:** `3` repeated full-workload runs per configuration (`1,000` and `10,000` for both Baseline and Entry) using `time.perf_counter()` across `Load`, `Index`, `Query`, `Serialize` (`format_answer_row` via `json.dumps(..., allow_nan=False)`), and `Total`, reporting median values, per-question `p50`/`p95` latencies, and query throughput (`Q/s`), plus `3`-repeat subprocess end-to-end `process_to_file` runs (`python Renewal/solve.py ... -o <tmp.jsonl>`).
  - **Memory:** Isolated full-workload `tracemalloc.get_traced_memory()` peak in MiB with `gc.collect()` before and after each run (separate from timing runs so `tracemalloc` overhead never distorts wall times). *Note: This measures Python-traced allocator memory (`tracemalloc`), not OS process RSS, because third-party `psutil` is excluded under the stdlib-only constraint.*

### Full-workload benchmark summary (3-run medians; [`results/benchmark_1000.json`](results/benchmark_1000.json), [`results/benchmark_10000.json`](results/benchmark_10000.json))

| People | Approach | Load (ms) | Index (ms) | Query (ms) | Serialize (ms) | Total (s) | Per-Q p50 / p95 (ms) | Query Q/s | Peak traced memory (MiB) | Checker (`check.py`) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| 1,000 | Baseline | 16.22 | 1.12 | 76.86 | 1.84 | 0.0942 | 0.5594 / 1.5032 | 1,574.27 | 3.01 | 20.00/20 (`605/605` PASS) |
| 1,000 | Entry | 11.85 | 11.55 | 3.67 | 0.99 | 0.0278 | 0.0301 / 0.0539 | 32,966.43 | 4.09 | 20.00/20 (`605/605` PASS) |
| 10,000 | Baseline | 101.19 | 9.07 | 5,966.69 | 10.33 | 6.0660 | 5.0095 / 9.4182 | 201.28 | 29.44 | 20.00/20 (`6,005/6,005` PASS) |
| 10,000 | Entry | 69.33 | 144.58 | 55.54 | 10.75 | 0.3188 | 0.0515 / 0.0787 | 21,625.30 | 41.28 | 20.00/20 (`6,005/6,005` PASS) |

- **Individual Run Total Times (s):**
  - `1,000` Baseline: `0.0902`, `0.0960`, `0.0942` | `1,000` Entry: `0.0353`, `0.0278`, `0.0270`
  - `10,000` Baseline: `7.0043`, `5.8065`, `6.0660` | `10,000` Entry: `0.3536`, `0.3188`, `0.2588`
- **In-Process Batch Speedups & Memory Overhead (Entry vs. Baseline, 3-run medians; separate from cold CLI):**
  - `1,000` people: **`3.39x`** end-to-end speedup (`0.0942 s -> 0.0278 s`), **`20.94x`** query-phase speedup (`76.86 ms -> 3.67 ms`), `1.356x` traced memory ratio.
  - `10,000` people: **`19.03x`** end-to-end speedup (`6.0660 s -> 0.3188 s`), **`107.44x`** query-phase speedup (`5,966.69 ms -> 55.54 ms`), `1.402x` traced memory ratio.
  - Exact full-workload parity (`121/121` and `1,201/1,201`) verified between Baseline and Entry.
- **Indexed-Only Cold CLI Process-to-File Timing (`python Renewal/solve.py <folder> -o <tmp.jsonl>`, 3-run medians; indexed Entry only, not compared against Baseline CLI):**
  - `1,000` people: **`0.3209 s`** median (`0.321 s`; runs: `0.2800 s`, `0.4435 s`, `0.3209 s`) — Python startup + disk load + index + solve + UTF-8 JSONL write.
  - `10,000` people: **`0.6373 s`** median (`0.637 s`; runs: `0.6095 s`, `0.8372 s`, `0.6373 s`) — Python startup + disk load + index + solve + UTF-8 JSONL write.

### Incremental live update vs. full rebuild across 5 event categories (3-run medians; [`results/incremental_benchmark.json`](results/incremental_benchmark.json), `timestamp_utc: 2026-12-13T07:57:19Z`)

All 5 event categories affect `6 / 121` questions (`1,000`) and `6 / 1,201` questions (`10,000`), pass exact parity against both naive affected-question recomputation and full `prepare()` rebuild across all questions, and maintain unchanged table counts on duplicate replay (`0.0036–0.0070 ms`):

| People | Category (Scope, Tasks) | Event insert (ms) | Recompute affected (ms) | Incremental total (ms) | Naive incremental (ms) | Full rebuild (ms) | Speedup vs. full rebuild | Speedup vs. naive | Duplicate replay (ms) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | `chat` (task, 1) | 0.0458 | 0.3804 | 0.4262 | 4.3534 | 16.2981 | **38.24x** | **10.21x** | 0.0044 |
| 1,000 | `handoffs` (task, 1) | 0.0431 | 0.3958 | 0.4389 | 3.5045 | 16.0158 | **36.49x** | **7.98x** | 0.0049 |
| 1,000 | `signoffs` (room, 2) | 0.0515 | 0.4016 | 0.4531 | 4.2396 | 17.7080 | **39.08x** | **9.36x** | 0.0042 |
| 1,000 | `mail` (room, 2) | 0.0499 | 0.3562 | 0.4061 | 3.6145 | 16.0509 | **39.52x** | **8.90x** | 0.0049 |
| 1,000 | `access` (room, 2) | 0.0513 | 0.0845 | 0.1358 | 0.7704 | 15.6372 | **115.15x** | **5.67x** | 0.0036 |
| 10,000 | `chat` (task, 1) | 0.0642 | 0.5124 | 0.5766 | 38.1412 | 261.6398 | **453.76x** | **66.15x** | 0.0064 |
| 10,000 | `handoffs` (task, 1) | 0.0666 | 0.5288 | 0.5954 | 35.6877 | 229.2178 | **384.98x** | **59.94x** | 0.0056 |
| 10,000 | `signoffs` (room, 2) | 0.0715 | 0.4962 | 0.5677 | 36.1328 | 227.9353 | **401.51x** | **63.65x** | 0.0055 |
| 10,000 | `mail` (room, 2) | 0.0725 | 0.4787 | 0.5512 | 37.3062 | 242.5767 | **440.09x** | **67.68x** | 0.0061 |
| 10,000 | `access` (room, 2) | 0.0870 | 0.1867 | 0.2737 | 17.3516 | 575.2073 | **2,101.60x** | **63.40x** | 0.0070 |

- **Records Re-Read After a Change:** Zero disk re-reads, zero cross-task recomputation. Only the new record is inserted into its `(org, room)` / `(org, task)` index bucket(s) and only `affected_questions` (`6` of `1,201` at 10k) are re-answered, with exact parity verified against both full `prepare()` rebuild across all questions and naive recomputation.

---

## Ambiguities, interpretations, limitations & human judgement

- **Same-timestamp tie-breaking (Phase 11):** Across all timestamped tables (`access`, `documents`, `mail`, `policy`, `signoffs`, `chat`, `handoffs`, `reminders`), records sharing the exact same second `at` are ordered uniformly by `(at_sec, id)` (and `(revision, at_sec, id)` for issued quotations), guaranteeing order-independent determinism even when input JSONL lines are shuffled.
- **Viewer authorization vs. staff role (Phase 11):** Authorization is governed strictly by the `(org, room, viewer)` `access` ledger (latest record at `<= q_at` must have `state == "grant"` and viewer must exist in `(org, staff)`), rather than filtering by staff role. While all granted viewers in the provided `1,000` and `10,000` datasets hold `role="lead"`, non-lead staff members with an explicit room `"grant"` are also honored.
- **Checker isolation:** `checks.jsonl` is never read by `solve.py`, `agent.py`, or `bench.py` (verified via `tests/test_business_rules_matrix.py` on folders omitting `checks.jsonl`).
- **CI runner status:** Remote GitHub Actions CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml), `ubuntu-24.04`) **PASSED** across Python `3.9`, `3.10`, `3.11`, and `3.12` for commit `559bc5f1d0786739510d9a47f2c9082afb1bd4ce` ([run 49085571438](https://github.com/SivaPanyam/Renewal/actions/runs/49085571438)). The updated workflow now also sets `RENEWAL_FULL_PARITY=1` on Python `3.12` and runs a separate `frontend-smoke` job for `Renewal/tests_ui/test_dashboard_adapter.py`, requiring a fresh CI check on push.
- **OS RSS vs. Python-traced memory:** Keeping zero third-party dependencies (`psutil` excluded) means memory is measured via stdlib `tracemalloc` (Python-allocated heap peak) rather than OS process RSS.
- **What still needs human judgement:** Approving or granting price exceptions, deciding whether to send the prepared capacity-hold draft, reviewing quarantined records under `--tolerant`, and escalating missed cut-offs. No mail, orders, or real reminders are ever sent.

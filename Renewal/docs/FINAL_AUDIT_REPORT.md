# WorkElate Renewal Track — Final Audit & Verification Report

**Workspace:** `C:\Users\sivap\OneDrive\Desktop\paytm\WorkElate-Both-Participants`  
**Scope:** Phases 0–9 end-to-end engineering hardening, verification, benchmarking, CI, and documentation for the WorkElate **Renewal ("Are the 12 buses booked?")** track.

---

## 1. Executive Summary

The WorkElate Renewal implementation (`Renewal/solve.py`, `Renewal/agent.py`, `Renewal/bench.py`) has been hardened from its Phase 0 baseline (`294bbf2`) through independent regression testing, core solver isolation/atomicity fixes, 10-scenario live-event verification, full-workload 3-run benchmarking, live-change & privacy demonstration upgrades, and CI workflow setup.

- **Official Correctness:** **`40.00/40 PASS`** across both datasets — Pilot `121/121` (`605/605` groups, `20.00/20 PASS`) and Rollout `1,201/1,201` (`6,005/6,005` groups, `20.00/20 PASS`).
- **Automated Regression Suite:** **`67/67 PASS`** in `unittest` across 12 test modules (up from the Phase 1 pre-hardening baseline of `45 passed / 12 failed` that exposed all 12 targeted defects).
- **Live-Event Parity & Idempotency:** All `10/10` live-event scenarios (access grant/revocation, amendments, quotations + mail provenance, signoffs, handoffs, reservation receipts, reminders, retroactive historical insertions, identical duplicate replay across all 10 tables, and conflicting duplicate rejection across all 10 tables) match full `prepare()` rebuilds and naive evaluation identically.
- **Full-Workload Performance:** `22.23x` end-to-end speedup (`0.4151 s` vs. `9.2255 s`) and `74.26x` query speedup (`122.66 ms` vs. `9,108.29 ms`) at `10,000` people, plus `489.83x` incremental update speedup (`1.1774 ms` vs. `576.7238 ms` full rebuild).
- **Official Kit Integrity:** Zero modifications to `Renewal/data/`, `Renewal/check.py`, `Renewal/GUIDE.md`, `Renewal/README.md`, `Renewal/PUNE-CASE.md`, `Renewal/STORY.md`, or `Renewal/starter.py`.

---

## 2. Original Implementation Gaps (from Phase 0 Audit)

The Phase 0 audit (`Renewal/docs/REQUIREMENTS_AUDIT.md`, commit `a2d6840`) against `Renewal/GUIDE.md`, `Renewal/README.md`, and `Renewal/SUBMISSION.md` identified:
- **9 confirmed defects** across multi-org key isolation (`solve.py` & `agent.py`), duplicate-vs-conflict conflation, non-atomic `apply_event()` mutation, `explain_question()` global truncation/missing diagnostics, missing `--live-change` demo, incomplete `bench.py` instrumentation (sampled 10k naive memory, missing phase/percentile/checker metrics), missing UTF-8 `-o` CLI output flag, and absence of automated tests and CI.
- **4 latent risks:** naive ISO timestamp acceptance (`parse_ts_sec`), missing `task_at <= q_at` gate (`answer` & `answer_naive`), invalidation routing fragility under bare-ID collisions, and substring false positives in `_assert_safe_supplier_draft()`.
- **3 optional enhancements:** $O(\log H)$ `bisect_right` in `then_owner()`, structured all-`null` JSON output on revoked stops in `agent.py`, and machine-readable benchmark JSON export.

---

## 3. Confirmed Defects and Their Root Causes (9 Phase 0 Items -> Fixed)

| # | Defect | Root Cause in Baseline (`294bbf2`) | Resolution Phase & Fix |
| --- | --- | --- | --- |
| 1 | **REQ-01a: Bare-ID keys in `solve.py` `Context`** | `seen`, `at_sec`, `doc_eff_sec`, `doc_access_ends_sec`, `doc_meta`, `mail_meta`, `task_times`, and `reminder_due_sec` omitted `org` (and `room`), allowing cross-org collisions (`20/20` rooms in `1000`, `200/200` rooms in `10000`, `10`/`100` staff IDs/emails). | **Phase 2 (`ab66d34`):** Keyed `staff`/`tasks` by `(org, id)` and room-scoped tables by `(org, room, id)` via `_record_key()` and `records_by_key`. |
| 2 | **REQ-01b: Unscoped lookups in `agent.py`** | `_pick_replay_event` and `run_walkthrough` matched `t["id"] == task_id` and `q["task"] == task_id` without filtering by `org`. | **Phase 5 (`aff1eb8`):** Added `--org` CLI option and `_resolve_task_org()` to disambiguate or fail cleanly on multi-org collisions. |
| 3 | **REQ-02: Duplicate vs. conflict conflation** | `_dedupe_tables`, `prepare`, and `apply_event` checked `rid in seen` only, silently ignoring conflicting payloads sharing an ID. | **Phase 2 (`ab66d34`):** Stored full record under composite key in `records_by_key`; exact match returns `duplicate=True, conflict=False`, differing payload raises `ValueError` with zero state mutation. |
| 4 | **REQ-03a: Non-atomic `apply_event()` mutation** | `apply_event()` mutated `context.seen[table]` and `context.tables[table]` before `_index_record()` parsed timestamps/fields. | **Phase 2 (`ab66d34`):** Introduced two-phase `_stage_record()` validate-then-commit before mutating any `Context` field. |
| 5 | **REQ-07: `explain_question()` truncation & missing diagnostics** | Global `len(rejected) >= 3` cap allowed amendments to crowd out quotations, reservation mails, handoffs, and chats; omitted unauthorized-sender, out-of-window, post-receipt mails, and non-VP chats. | **Phase 2 (`ab66d34`):** Replaced global cap with independent `<= 3` per-category caps and added full mail/signoff/chat/policy rejection diagnostics. |
| 6 | **REQ-09: Missing live-change before/after diff demo** | `agent.py` only supported chronological walkthrough and `--replay` idempotency. | **Phase 5 (`aff1eb8`):** Added `--live-change` and `--demo-all` (`run_live_change_demo()`) with structured before/after diffs and post-mutation duplicate replay. |
| 7 | **REQ-10: Incomplete `bench.py` instrumentation** | 10k naive memory defaulted to a 100-question sample; lacked phase breakdown, median/p95/QPS, multi-run repeats, and integrated `check.py` scores. | **Phase 4 (`78add1d`):** Rebuilt `bench.py` for 3-repeat full-workload runs, phase timings (`Load`, `Index`, `Query`, `Serialize`), `p50`/`p95`/`QPS`, full `tracemalloc`, `check.py` verification, and JSON exports in `Renewal/results/`. |
| 8 | **REQ-11: Missing UTF-8 `-o` / `--output` flag** | `solve.py` wrote only to stdout; PowerShell `>` redirection produced UTF-16 LE BOM files. | **Phase 2 (`ab66d34`):** Added `-o` / `--output` writing strict UTF-8 with `\n` line endings. |
| 9 | **REQ-12: Missing test suite & CI pipeline** | No `Renewal/tests/` suite or `.github/workflows/ci.yml` existed. | **Phases 1, 3, 6 (`08b86ae`, `e787cdc`, `43f2ce9`):** Created 12 `unittest` modules (`67` tests) and `.github/workflows/ci.yml`. |

*(All 4 latent risks and 3 optional enhancements from Phase 0 were also resolved: strict `tzinfo` validation in `parse_ts_sec()`, `task_at <= q_at` gate in `answer()` and `answer_naive()`, $O(\log H)$ `bisect_right` in `then_owner()`, `\b...\b` word-boundary regexes in `_assert_safe_supplier_draft()`, and structured all-`null` JSON output on revoked stops in `agent.py`.)*

---

## 4. Changes Implemented (by Phase)

- **Phase 0 (`a2d6840`):** Read-only data invariant audit (`1,000` and `10,000`, excluding `checks.jsonl`) and initial `REQUIREMENTS_AUDIT.md` traceability matrix.
- **Phase 1 (`08b86ae`):** Built independent `Renewal/tests/` suite (`57` initial tests) encoding specification contracts directly from `GUIDE.md` and `PUNE-CASE.md`. Pre-hardening run yielded `45 passed / 12 failed`, cleanly exposing all 12 targeted defects.
- **Phase 2 (`ab66d34`):** Hardened `Renewal/solve.py`: composite `(org, [room,] id)` keys across `Context`, `records_by_key` conflict detection, two-phase `_stage_record()` validation, strict `tzinfo` enforcement in `parse_ts_sec()`, `task_at <= q_at` gating, $O(\log H)$ `bisect_right` in `then_owner()`, per-category rejection diagnostics in `explain_question()`, and `-o` / `--output` UTF-8 flag. Brought Phase 1 tests to `57/57 PASS`.
- **Phase 3 (`e787cdc`):** Added `TestLiveEventVerification` (`10` comprehensive multi-room incremental scenarios in `Renewal/tests/test_event_replay.py`), bringing suite total to `67/67 PASS`.
- **Phase 4 (`78add1d`):** Upgraded `Renewal/bench.py` for 3-repeat full-workload timing, isolated full-workload `tracemalloc` memory profiling, `check.py` integration, and incremental-vs-rebuild benchmarking; saved verified JSON artifacts in `Renewal/results/`.
- **Phase 5 (`aff1eb8`):** Upgraded `Renewal/agent.py` with `--org`, `--live-change`, `--demo-all`, structured all-`null` JSON on revoked stops, and `\b...\b` word-boundary draft safety assertions; authored `Renewal/docs/DEMO_GUIDE.md`.
- **Phase 6 (`43f2ce9`):** Added `.github/workflows/ci.yml` (validated locally via `yaml.safe_load`) and saved official checker transcripts (`Renewal/results/check_pilot_1000.txt`, `Renewal/results/check_rollout_10000.txt`).
- **Phases 8 & 9 (current commit):** Finalized `Renewal/SUBMISSION.md`, root `README.md`, `Renewal/docs/REQUIREMENTS_AUDIT.md`, and `Renewal/docs/FINAL_AUDIT_REPORT.md` with exact verified metrics and final quality gate.

---

## 5. Files Created and Modified

- **Modified:**
  - `README.md` (added Renewal implementation overview, quick-start commands, and doc links while preserving official kit links)
  - `Renewal/SUBMISSION.md` (updated architecture, verified scores, 3-run full-workload & incremental benchmark tables, demo/CI notes, limitations; preserved blank `Team` / `Members` placeholders)
  - `Renewal/solve.py` (hardened composite keys, atomic staging, tzinfo validation, `task_at <= q_at`, `bisect_right`, `explain_question`, `-o` UTF-8 CLI)
  - `Renewal/agent.py` (added `--org`, `--live-change`, `--demo-all`, revoked all-`null` JSON, `\b...\b` draft safety)
  - `Renewal/bench.py` (3-repeat full-workload timing, phase/percentile/QPS metrics, full `tracemalloc`, `check.py` scoring, JSON export)
  - `Renewal/docs/REQUIREMENTS_AUDIT.md` (updated `Final Verification Status` for `REQ-01`..`REQ-12` to `Verified / PASS`)
- **Created:**
  - `.github/workflows/ci.yml`
  - `Renewal/docs/DEMO_GUIDE.md`
  - `Renewal/docs/FINAL_AUDIT_REPORT.md`
  - `Renewal/results/benchmark_1000.json`, `Renewal/results/benchmark_10000.json`, `Renewal/results/benchmark_environment.json`, `Renewal/results/incremental_benchmark.json`, `Renewal/results/check_pilot_1000.txt`, `Renewal/results/check_rollout_10000.txt`
  - `Renewal/tests/__init__.py`, `Renewal/tests/helpers.py`, and 12 test modules (`test_access_control.py`, `test_agreement.py`, `test_approval.py`, `test_event_replay.py`, `test_followup.py`, `test_input_validation.py`, `test_integration.py`, `test_parsing.py`, `test_price.py`, `test_reminders.py`, `test_solver_parity.py`, `test_temporal_boundaries.py`)
- **Untouched Official Kit Files & Data:**
  - `Renewal/data/1000/renewal/*`, `Renewal/data/10000/renewal/*`, `Renewal/check.py`, `Renewal/GUIDE.md`, `Renewal/README.md`, `Renewal/PUNE-CASE.md`, `Renewal/STORY.md`, `Renewal/starter.py`

---

## 6. Automated Test Counts and Results

- **Pre-Hardening (Phase 1 baseline against `294bbf2`):** `45 passed / 12 failed` (`57` initial tests), exposing all 12 targeted defects (bare-ID collisions, conflict conflation, non-atomic `apply_event()`, naive timestamp acceptance, missing `task_at <= q_at` gate, `explain_question()` truncation/omissions, missing `-o` UTF-8 flag).
- **Post-Hardening (Phases 2–9 via `python -m unittest discover -s Renewal/tests -v`):** **`67/67 PASS`** (`0` failures, `0` skipped, `4.991s`):
  - `test_access_control.py` (`5`), `test_agreement.py` (`6`), `test_approval.py` (`6`), `test_event_replay.py` (`13`), `test_followup.py` (`5`), `test_input_validation.py` (`6`), `test_integration.py` (`4`), `test_parsing.py` (`5`), `test_price.py` (`7`), `test_reminders.py` (`3`), `test_solver_parity.py` (`3`), `test_temporal_boundaries.py` (`4`).

---

## 7. Official Checker Results

| Dataset | Command | Complete / Missing | Group Breakdown | Score & Status |
| --- | --- | --- | --- | --- |
| Pilot (`1,000`) | `python Renewal/check.py renewal 1000 Renewal/pilot.jsonl` | `121/121` \| `0 missing` | `agreement 121/121`, `price 121/121`, `approval 121/121`, `followup 121/121`, `next 121/121` (`605/605`) | **`20.00/20 PASS`** |
| Rollout (`10,000`) | `python Renewal/check.py renewal 10000 Renewal/rollout.jsonl` | `1,201/1,201` \| `0 missing` | `agreement 1201/1201`, `price 1201/1201`, `approval 1201/1201`, `followup 1201/1201`, `next 1201/1201` (`6,005/6,005`) | **`20.00/20 PASS`** |
| **Combined** | — | **`1,322/1,322` \| `0 missing`** | **`6,610/6,610` groups** | **`40.00/40 PASS`** |

*(Saved verbatim in `Renewal/results/check_pilot_1000.txt` and `Renewal/results/check_rollout_10000.txt`.)*

---

## 8. Before-and-After Performance Measurements

### Methodology Change (Phase 0 vs. Phase 4)
- **Phase 0 (`294bbf2`):** Single-shot timings (`1.728 s` / `0.100 s` at 1k; `82.400 s` / `0.485 s` at 10k) where 10k Baseline peak memory (`25.76 MiB`) used a 100-question `tracemalloc` sample and lacked phase breakdowns, percentiles, and integrated `check.py` scores.
- **Phase 4 (`78add1d`, `Renewal/results/*.json`):** `3` repeated full-workload timing runs per configuration (`time.perf_counter()`), median aggregation, per-question `p50`/`p95`/`QPS`, full-workload isolated `tracemalloc` peak memory (Python-traced heap, separated from timing runs, not OS RSS), exact parity verification, and `check.py` validation on both datasets.

| People | Approach | Load (ms) | Index (ms) | Query (ms) | Serialize (ms) | Total (s) | Per-Q p50 / p95 (ms) | Throughput (Q/s) | Peak traced mem (MiB) | Checker |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| 1,000 | Baseline | 45.27 | 1.44 | 58.61 | 0.92 | 0.0991 | 0.5014 / 1.0232 | 2,064.42 | 2.97 | 20.00/20 PASS |
| 1,000 | Entry | 16.51 | 12.37 | 3.02 | 0.87 | 0.0326 | 0.0273 / 0.0384 | 40,005.29 | 4.04 | 20.00/20 PASS |
| 10,000 | Baseline | 94.95 | 8.82 | 9,108.29 | 10.16 | 9.2255 | 5.2352 / 21.6470 | 131.86 | 28.74 | 20.00/20 PASS |
| 10,000 | Entry | 86.43 | 163.81 | 122.66 | 15.49 | 0.4151 | 0.0546 / 0.2506 | 9,791.58 | 40.58 | 20.00/20 PASS |

- **Speedups (3-run medians):** `3.04x` end-to-end / `19.38x` query at `1,000`; **`22.23x` end-to-end / `74.26x` query** at `10,000`.
- **Incremental vs. Full Rebuild (3-run medians, `1` task / `6` affected questions):**
  - `1,000`: `1.0765 ms` incremental vs. `40.1771 ms` full rebuild (**`37.32x`**) and `21.2616 ms` naive (`19.75x`); duplicate replay `0.0052 ms`.
  - `10,000`: `1.1774 ms` incremental vs. `576.7238 ms` full rebuild (**`489.83x`**) and `170.4651 ms` naive (`144.78x`); duplicate replay `0.0059 ms`.

---

## 9. Incremental Update Verification

All `10/10` live-event scenarios in `TestLiveEventVerification` (`Renewal/tests/test_event_replay.py`) pass with zero under-invalidation, exact parity against full `prepare()` rebuild across all context questions, and strict duplicate idempotency:
1. `test_01_access_grant_and_revocation` — Live grant (`st_backup`) and mid-timeline revocation (`st_lead`), preserving earlier stops (`q_lead_early`) and unrelated rooms (`q_other_room`).
2. `test_02_agreement_amendment` — Live signed amendment in series `A` updating `riders` and `current`.
3. `test_03_supplier_quotation_and_supporting_email` — Out-of-order and in-order quotation + supplier `received` mail provenance (`rev 1 -> rev 2`).
4. `test_04_vp_and_finance_signoffs` — Sequential VP and finance signoffs transitioning `cleared: False -> True` and `action: request_hold -> review_price`.
5. `test_05_ownership_handoff` — Accepted handoff updating `owner`, `handoff`, and `reminder: keep -> replace`.
6. `test_06_valid_reservation_receipt` — Qualifying `HOLD` receipt closing active task (`action=closed`, `reminder=cancel`) while preserving pre-receipt stops (`open`).
7. `test_07_reminder_update` — Live open reminder matching target ring/owner transitioning `reminder -> keep`.
8. `test_08_retroactive_historical_events` — Backdated handoff re-evaluating `then_owner()` for an existing receipt + backdated amendment in series `B`.
9. `test_09_identical_duplicate_replay_across_tables` — Exact replay across all `10` tables returns `duplicate=True, conflict=False`, empty `affected_tasks`/`affected_questions`, and unchanged store counts.
10. `test_10_conflicting_duplicate_handling_across_tables` — Mutated payload sharing composite key across all `10` tables raises `ValueError` with zero mutation to `ctx.tables`, `ctx.seen`, `ctx.records_by_key`, or answers.

---

## 10. Security and Privacy Verification

- **Cross-Org ID Collision Isolation:** Verified against active `ZZ`-vs-`TW` room collisions (`20/20` in `1000`, `200/200` in `10000`) and staff ID/email overlaps (`10` / `100`). All `Context` structures isolate via `(org, id)` / `(org, room, id)`, and `agent.py` scopes task/question resolution by `org` (`--org` / `_resolve_task_org()`).
- **Revoked Viewer Redaction:** Verified in `test_access_control.py`, `test_integration.py`, and `agent.py` (`x1c2d4486a21a`). Revoked viewers receive all-`null` output across all 5 groups and `Access denied or unauthorized for viewer ... No task details disclosed.` with zero leaked task, room, agreement, price, or staff fields.
- **Supplier Draft Word-Boundary Safety:** `_assert_safe_supplier_draft()` in `Renewal/agent.py` uses compiled `\b...\b` regexes (`FORBIDDEN_DRAFT_WORDS`), `%` / currency / `/yr` patterns, `HOLD <lot> / ` prefix checks, and numeric amount checks—preventing both sensitive leaks and substring false positives.
- **Atomic Ingestion Validation:** `_stage_record()` validates every field, type, and timezone-aware timestamp before mutating `Context`, preventing partial/corrupted state on malformed or conflicting events (`test_input_validation.py`, `test_event_replay.py`).

---

## 11. Requirements Traceability Matrix (`REQ-01` .. `REQ-12`)

| Req ID | Requirement Summary | Verification Evidence | Final Status |
| --- | --- | --- | --- |
| **REQ-01** | Strict multi-org isolation | Composite `(org, [room,] id)` keys in `solve.py`; `--org` in `agent.py`; `test_access_control.py` | **Verified / PASS** |
| **REQ-02** | Deterministic duplicate vs. conflict handling | `records_by_key` equality check; `test_09` & `test_10` across all 10 tables | **Verified / PASS** |
| **REQ-03** | Atomic ingestion & timezone-aware ISO parsing | `_stage_record()` + `parse_ts_sec()` `tzinfo` guard; `test_parsing.py`, `test_input_validation.py` | **Verified / PASS** |
| **REQ-04** | Read only records at `<= q_at` including `task_at <= q_at` | Gated in `answer()` & `answer_naive()`; `test_temporal_boundaries.py` | **Verified / PASS** |
| **REQ-05** | Follow-up historical ownership (`then_owner`) | $O(\log H)$ `bisect_right` in `then_owner()`; `test_followup.py` | **Verified / PASS** |
| **REQ-06** | Minimal incremental invalidation scope | Task/room/org-scoped invalidation in `apply_event()`; `test_event_replay.py` (10/10) | **Verified / PASS** |
| **REQ-07** | Clear evidence citations & multi-category rejections | Per-category caps + full mail/chat/signoff diagnostics in `explain_question()` | **Verified / PASS** |
| **REQ-08** | Privacy & capacity-only supplier draft | `\b...\b` regexes + revoked all-`null` JSON in `agent.py`; `test_access_control.py` | **Verified / PASS** |
| **REQ-09** | Live-change before/after demonstration | `--live-change` & `--demo-all` in `agent.py`; `Renewal/docs/DEMO_GUIDE.md` | **Verified / PASS** |
| **REQ-10** | Measured performance & baseline comparison | 3-run full-workload & incremental `bench.py`; `Renewal/results/*.json` | **Verified / PASS** |
| **REQ-11** | One-command UTF-8 JSONL fresh-folder CLI | `-o` / `--output` UTF-8 flag in `solve.py`; `test_integration.py` | **Verified / PASS** |
| **REQ-12** | Automated regression & CI verification | `67/67 PASS` in `Renewal/tests/`; `.github/workflows/ci.yml` validated via `yaml.safe_load` | **Verified / PASS** |

---

## 12. Remaining Limitations

1. **Remote GitHub Actions Runner:** `.github/workflows/ci.yml` was validated locally via `yaml.safe_load` and its constituent commands were verified locally, but remote execution on GitHub `ubuntu-latest` (`3.9`–`3.12`) awaits repository push.
2. **OS Process RSS Not Measured:** Under the stdlib-only constraint (excluding third-party `psutil`), memory is reported via Python `tracemalloc` peak traced heap rather than OS RSS.
3. **Team / Members Placeholders:** `**Team** __________   **Members** __________` in `Renewal/SUBMISSION.md` is intentionally left blank for the submitter to fill in.
4. **Local `__pycache__`:** `Renewal/__pycache__/` exists locally from running Python tests/scripts and remains untracked (`git status -s`).

---

## 13. Commit Hashes

Session commit history (`git log --oneline`, prior to the Phase 8/9 finalization commit):

- `43f2ce9` — `ci: add GitHub Actions workflow and save verified checker outputs`
- `aff1eb8` — `feat(demo): enhance agent.py live-change demo, draft safety, and DEMO_GUIDE.md`
- `78add1d` — `perf(bench): add full-workload benchmark suite and verified JSON results`
- `e787cdc` — `test(replay): verify all 10 live event scenarios against full rebuild`
- `ab66d34` — `fix(solve): harden composite isolation, atomic validation, temporal gate, and explain traces`
- `08b86ae` — `test: add independent Phase 1 regression test suite`
- `a2d6840` — `docs: add Phase 0 requirements audit and traceability matrix`
- `294bbf2` — `Add deterministic Renewal solver, demo, benchmark, outputs, and submission report`
- `3b5b072` — `Initial commit: WorkElate Renewal challenge files`

*(Phase 8/9 documentation and final audit report are recorded in the subsequent `docs: finalize SUBMISSION.md, README, and Phase 9 final audit report` commit.)*

---

## 14. Final Submission-Readiness Assessment

| Category | Maximum score | Verified evidence | Status |
| --- | ---: | --- | --- |
| Correctness | 40 | Official checker results (`605/605` + `6,005/6,005` = `6,610/6,610`, `40.00/40 PASS`) | Verified (40.00/40) |
| Live changes and safety | 20 | 67/67 tests, 10/10 live-event scenarios vs full rebuild, duplicate replay, privacy & draft assertions | Ready (evidence-backed) |
| Performance | 20 | Full-workload 3-run benchmarks (`Renewal/results/*.json`), `22.23x` end-to-end / `74.26x` query speedup at 10k, `489.8x` incremental vs rebuild | Ready (evidence-backed) |
| Clear next step | 10 | `agent.py --demo-all`, multi-category `explain_question()`, `docs/DEMO_GUIDE.md` | Ready (evidence-backed) |
| Reproducibility | 10 | `-o` UTF-8 flag, byte-for-byte determinism, `.github/workflows/ci.yml` validated locally via `yaml.safe_load` | Ready (remote CI pending push) |

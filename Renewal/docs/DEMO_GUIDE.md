# WorkElate Renewal — Judge Demonstration Guide

Offline, deterministic, stdlib-only walkthrough for the **Renewal ("Are the 12 buses booked?")** track.
Run all commands below from inside the `Renewal/` directory (`cd Renewal`), or prefix script/data paths with `Renewal/` from the repository root.

---

## 1. Opening Question Evidence & Multi-Category Rejections

**Command:**
```powershell
python solve.py data/1000/renewal --explain x29e267e6f08b
```

**Expected Behavior & Key Takeaways:**
- Evaluates Leena Das's (`xaa10b75e30fd`) opening question `x29e267e6f08b` at `2026-12-14T16:12+05:30` for task `x79d7179279ab`.
- **Owner & Follow-up:** Identifies Arjun Mehta (`x3a55a8c76652`) as active owner (original task owner; `due=2026-12-14T15:30+05:30`, `state=overdue`, `receipt=none`).
- **Agreement & Price:** Resolves signed agreement `xe0bab9171b00` (Lot `PN-N12`, desk `pune.nights@copperleaf.example`, cutoff `17:00+05:30`) with signed rider `xf193cf1f065f` (`current=INR 5,280,000/yr`), and issued quotation `xd45d4a1e193d` via received supplier mail `x644f190f879f` (`annual=INR 5,808,000/yr`, `1000 bps`, `year_one=INR 5,928,000`).
- **Approval & Next Action:** Under policy `xd08f8b22adbc`, `over_limit=True`, `cleared=False`, `paused=False` (VP chat `xec21a9c1ba3a`), yielding `action=request_hold`, `reminder=keep`, `ring=2026-12-14T15:15+05:30`, `ledger=x414554e45b39`.
- **Multi-Category Rejected Evidence:** Surfaces tempting/rejected records per category (`Amendment`, `Quotation`, `Mail`, `Handoff`, `Signoff`, `Chat`) strictly at `<= 16:12+05:30` within `org=TW` and the task's room—no future or cross-org (`ZZ`) leaks.

---

## 2. Revoked Viewer Privacy & Redaction

**Command:**
```powershell
python solve.py data/1000/renewal --explain x1c2d4486a21a
```

**Expected Behavior & Key Takeaways:**
- Viewer `xae53c8ef8e92` has revoked room access at `2026-12-14T16:12+05:30`.
- Outputs `Access denied or unauthorized for viewer xae53c8ef8e92 in org TW. No task details disclosed.`
- Zero task IDs, room IDs, agreement/lot identifiers, prices, or staff names are revealed. (In `agent.py`, the same stop emits the structured all-`null` JSON object `{"q": "x1c2d4486a21a", "agreement": null, "price": null, "approval": null, "followup": null, "next": null}` alongside the privacy-safe explanation.)

---

## 3. Full Chronological Walkthrough, Duplicate Replay & Live-Change Demo

**Command:**
```powershell
python agent.py data/1000/renewal --task x79d7179279ab --demo-all
```
*(Equivalent to passing `--replay --live-change`. Add `--org TW` to explicitly scope multi-org task IDs; `agent.py` auto-resolves unambiguous IDs and raises a clear error if ambiguous across orgs.)*

**Expected Behavior & Key Takeaways:**

1. **Chronological Walkthrough (7 stops, `16:12` to `17:01 IST`):**
   - **Stop 1 (`16:12 IST`, `x1c2d4486a21a`):** Revoked viewer receives structured all-`null` JSON + redacted `explain_question()` output.
   - **Stop 2 (`16:12 IST`, `x29e267e6f08b`):** Opening authorized stop prints full structured JSON + `explain_question()` + simulated internal reminder (`request_hold`, `keep`) + capacity-only supplier draft (`HOLD PN-N12 / ...`). Draft safety is enforced via word-boundary regexes and currency/amount assertions so no prices, `bps`, limits, or approvals leak.
   - **Stop 3 (`16:24 IST`, `x954aca84c401`):** Accepted handoff `x130512d1091d` transfers owner `x3a55a8c76652 -> xac8a486478f2`; reminder changes `keep -> replace`.
   - **Stop 4 (`16:36 IST`, `x95059ed16e61`):** Revised quote `x35ec18e5b3f6` via `x0ad7447ef945` reduces increase to `409 bps` (`over_limit: True -> False`).
   - **Stop 5 (`16:43 IST`, `x6f6af0e1c895`):** VP signoff `xeec63472343e` + Finance signoff `xdbe476a463e2` set `cleared: False -> True`, shifting `action: request_hold -> review_price` (supplier draft suppressed).
   - **Stop 6 (`16:48 IST`, `x708fb3f590a1`):** Delivered `HOLD PN-N12 /` receipt `x1621e74b446a` marks `state: overdue -> late`, `action: review_price -> closed`, `reminder: replace -> cancel`, `ring -> None`.
   - **Stop 7 (`17:01 IST`, `xf9f40e08dd4f`):** Post-cutoff snapshot remains `closed` (`late` receipt preserved).

2. **Duplicate Replay Proof (`--replay`):**
   - Replays existing task-linked record (`table=chat`, `org=TW`, `id=x1025a8b11c17`) twice through `solve.apply_event()`.
   - Verifies `duplicate=True` on both calls, `affected_questions=0`, unchanged store count (`165 -> 165`, single stored copy `1`), and identical answers across all 7 task questions.

3. **Live-Change Impact & Duplicate Replay (`--live-change`):**
   - On a cloned snapshot context, applies a deterministic VP pause chat event (`table=chat`, `id=xdemo_pause_x79d7179279ab`, `writer=x39d0d89b2229`, `at=2026-12-14T16:12+05:30`, `"Pause supplier contact — hold external outreach pending live VP review."`).
   - Prints **Before** JSON, event applied, affected tasks (`['x79d7179279ab']`) & questions (`7`), **After** JSON, changed groups diff (`approval.paused: False -> True`, `next.action: 'request_hold' -> 'pause_contact'`), and updated simulated actions (supplier draft immediately suppressed).
   - Replays that exact live event again via `apply_event()` and proves `duplicate=True`, `conflict=False`, unchanged store count (`166 -> 166`), and `7/7` identical question answers.

---

## 4. Fresh-Folder UTF-8 Solver Run & Official Checker

**Commands:**
```powershell
python solve.py data/1000/renewal -o pilot.jsonl
python check.py renewal 1000 pilot.jsonl

python solve.py data/10000/renewal -o rollout.jsonl
python check.py renewal 10000 rollout.jsonl
```
*(For any unseen evaluation folder: `python solve.py <fresh_folder> -o out.jsonl`.)*

**Expected Behavior & Key Takeaways:**
- `-o` / `--output` writes strict UTF-8 JSONL with `\n` line endings (avoiding Windows PowerShell `>` redirection UTF-16 LE BOM issues).
- Zero network calls, zero external dependencies, exact schema `{"q", "agreement", "price", "approval", "followup", "next"}`.
- `check.py` verifies `121/121 | 605/605 | 20.00/20 | PASS` on `1000` and `1201/1201 | 6005/6005 | 20.00/20 | PASS` on `10000`.

---

## 5. Performance Benchmark & Incremental Parity

**Command:**
```powershell
python bench.py
```

**Expected Behavior & Key Takeaways:**
- Compares Naive Baseline (`answer_naive`) vs. Indexed Entry (`prepare` + `register_questions` + `answer`) across both `1,000` and `10,000` datasets.
- Reports phase timings (`Load`, `Index`, `Query`, `Serialize`, `Total`), per-question latency (`p50`, `p95`, `QPS`), isolated `tracemalloc` peak memory, full-workload parity, official `check.py` scores, and incremental event update speedups (`apply_event` vs. full rebuild).
- Writes structured JSON artifacts to `results/`.

---

## 6. Automated Regression Test Suite

**Command:**
```powershell
python -m unittest discover -s tests -t .
```

**Expected Behavior & Key Takeaways:**
- Executes all unit, temporal-boundary, cross-org isolation, atomic `apply_event()`, duplicate/conflict detection, solver-parity, and CLI integration tests with `0` failures.

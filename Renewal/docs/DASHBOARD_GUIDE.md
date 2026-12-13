# RENEWAL · Interactive Decision Dashboard Guide

Optional Streamlit interface (`Renewal/dashboard.py`) built on top of the offline deterministic Renewal engine (`Renewal/solve.py` and `Renewal/agent.py`). All core solver and CLI flows remain **Python 3.9+ standard-library only** (`streamlit` is isolated in `Renewal/requirements-ui.txt`).

> **Simulation Safety Notice:** Simulation only — no emails, orders, payments or bookings are executed.

---

## 1. Installation (Optional UI Dependency)

From the repository root:

```powershell
pip install -r Renewal/requirements-ui.txt
```

(`Renewal/requirements-ui.txt` requires `streamlit>=1.40`, tested on Streamlit `1.56.0` and Python `3.12.10` / `3.9+`.)

---

## 2. One-Command Launch (From Repository Root)

```powershell
python -m streamlit run Renewal/dashboard.py
```

The dashboard opens directly onto **Decision Overview** for the Pune pilot case (`TW`, task `x79d7179279ab`, question `x29e267e6f08b` at `2026-12-14T16:12+05:30`).

---

## 3. Optional UI & Adapter Verification Commands

Compile-check all dashboard modules:

```powershell
python -m py_compile Renewal/ui/__init__.py Renewal/ui/styles.py Renewal/ui/engine_adapter.py Renewal/ui/components.py Renewal/dashboard.py
```

Verify adapter parity, revoked-viewer all-null redaction, and live VP pause/replay/resume transitions:

```powershell
python -c "import sys; sys.path.insert(0, 'Renewal'); import solve; from ui import engine_adapter; raw = engine_adapter.load_raw_dataset('1000'); ctx = engine_adapter.create_session_context(raw['tables'], raw['questions']); q = next(x for x in raw['questions'] if x['id']=='x29e267e6f08b'); assert engine_adapter.evaluate_question(ctx, q)['answer'] == solve.answer(q, ctx); q_rev = next(x for x in raw['questions'] if x['id']=='x1c2d4486a21a'); assert all(v is None for g, v in engine_adapter.evaluate_question(ctx, q_rev)['answer'].items()); print('Adapter sanity PASS')"
```

Run the core stdlib test suite (requires zero third-party packages):

```powershell
python -m unittest discover -s Renewal/tests -t Renewal -v
```

---

## 4. Judge Presenter Script (2–3 Minutes, 7 Steps)

1. **Step 1 — Decision Overview (`0:00–0:30`):**
   - Land on **Decision Overview** (`x29e267e6f08b`, `16:12 IST`, Leena Das).
   - Point to the **"Are the 12 buses booked?"** banner: **NO (`overdue`, `receipt=None`)**, `48` minutes left before the `17:00 IST` cutoff, owner Arjun Mehta.
   - Show why price (`1,000 bps`, `over_limit=True`, `cleared=False`) is separated from capacity hold (`action=request_hold`) and show the verified **capacity-only supplier draft** (`HOLD PN-N12 / ...`) with zero INR/bps/approval leaks.

2. **Step 2 — Timeline Explorer & Privacy Isolation (`0:30–1:00`):**
   - Switch to **Timeline Explorer**.
   - Click **Previous / Next** across the 7 Pune stops (`16:12` to `17:01 IST`): highlight the revoked `16:12` stop (`x1c2d4486a21a` for `xae53c8ef8e92`) returning all-`null` JSON and zero task/room metadata, followed by handoff (`16:24`), revised quote `409 bps` (`16:36`), VP + Finance clearance (`16:43`), qualifying `HOLD` receipt (`16:48`, `state=late`, `action=closed`, `reminder=cancel`), and cutoff lock (`17:01`).

3. **Step 3 — Evidence Inspector (`1:00–1:20`):**
   - Open **Evidence Inspector** on `x29e267e6f08b`.
   - Show winning records (`xe0bab9171b00`, rider `xf193cf1f065f`, quote `xd45d4a1e193d`, policy `xd08f8b22adbc`) alongside the **Rejected & Superseded Evidence** section (future rider `xe6e09bfb391c`, draft rider `x2b8877701fcd`, superseded `x751fa1968344`, non-selected quotes/mails/chats), strictly scoped to `(TW, room, at <= 16:12)`.

4. **Step 4 — Live Event Simulator (`1:20–2:00`):**
   - Open **Live Event Simulator** (isolated per-session `Context` clone).
   - Click **Apply VP Pause** (`paused: False -> True`, `action: request_hold -> pause_contact`, supplier draft suppressed), then **Replay Last Event** (`duplicate=True`, `0` changed questions, unchanged store count), then **Apply VP Resume** (capacity-only draft restored and verified safe).
   - Optionally demonstrate **Access Revocation** (wipes protected session state immediately) and **Reset Simulation**.

5. **Step 5 — Performance & Verification (`2:00–2:30`):**
   - Open **Performance & Verification**.
   - Highlight `check_pilot_1000.txt` (`605/605`, `20.00/20 PASS`) and `check_rollout_10000.txt` (`6,005/6,005`, `20.00/20 PASS`) = **`40.00/40 PASS`**.
   - Show the **Naive vs Indexed** batch comparison, **Indexed-Only Cold CLI** process-to-file timing, the **5-category incremental benchmark** (`chat`, `handoffs`, `signoffs`, `mail`, `access`), and the `tracemalloc` vs OS RSS methodology note.

6. **Step 6 — Architecture & Submission (`2:30–2:50`):**
   - Open **Architecture & Submission**.
   - Walk through the two SVG architecture diagrams (deterministic pipeline + two-phase incremental `apply_event`), composite `(org, [room,] id)` isolation against `ZZ` collisions, and zero-LLM determinism.

7. **Step 7 — CLI Parity Close (`2:50–3:00`):**
   - Note that the entire dashboard wraps `solve.py` and `agent.py` directly with zero duplicated rules; judges can reproduce every number in the terminal via `python Renewal/agent.py Renewal/data/1000/renewal --task x79d7179279ab --org TW --demo-all`.

# WorkElate · Participant kit

Choose a challenge and open its team guide. Each challenge stands on its own. All companies, people and records are fictional. Work locally and simulate every action.

## Will Mira catch her bus?

Identify the right rider among 29 active Mira Sens and decide which gate is safe using time-stamped evidence.

[Story PDF](Mira/WorkElate-Mira-and-the-910-shuttle.pdf) · [Team guide](Mira/README.md) · [Data and scoring](Mira/GUIDE.md) · [Submission template](Mira/SUBMISSION.md)

## Are the 12 buses booked?

Help Leena decide what to do about a missed follow-up, a disputed price and 12 buses before 5 pm.

[Story PDF](Renewal/WorkElate-The-5pm-Decision.pdf) · [Team guide](Renewal/README.md) · [Data and scoring](Renewal/GUIDE.md) · [Submission template](Renewal/SUBMISSION.md)

## Getting started

Extract the full archive. Open a terminal in your challenge folder. The guide gives the commands for the 1,000-person pilot and 10,000-person rollout. Use any language for your entry. The optional starter and local checker run with Python 3.9 or later using only the standard library.

---

## Renewal Track — Solution Overview & Quick Start

Offline, deterministic, Python 3.9+ stdlib-only implementation (`Renewal/solve.py`, `Renewal/agent.py`, `Renewal/bench.py`) verified on both the 1,000-person pilot (`121/121`, `605/605` groups, `20.00/20 PASS`) and 10,000-person rollout (`1,201/1,201`, `6,005/6,005` groups, `20.00/20 PASS`) for a combined `40.00/40 PASS`, plus `67/67` automated `unittest` checks.

### Quick-start commands (from repository root)

```powershell
# 1. Run deterministic solver with strict UTF-8 output and verify via official checker
python Renewal/solve.py Renewal/data/1000/renewal -o Renewal/pilot.jsonl
python Renewal/check.py renewal 1000 Renewal/pilot.jsonl

python Renewal/solve.py Renewal/data/10000/renewal -o Renewal/rollout.jsonl
python Renewal/check.py renewal 10000 Renewal/rollout.jsonl

# 2. Run chronological walkthrough, duplicate replay, and live-change demo
python Renewal/agent.py Renewal/data/1000/renewal --task x79d7179279ab --org TW --demo-all

# 3. Run automated regression & parity test suite (67/67 tests)
python -m unittest discover -s Renewal/tests -v

# 4. Run full-workload and incremental performance benchmarks (writes Renewal/results/*.json)
python Renewal/bench.py
```

### Documentation & Verification Artifacts

- [Submission Report](Renewal/SUBMISSION.md) — Architecture, official scores, 3-run full-workload & incremental benchmarks, and reproduction steps
- [Judge Demo Guide](Renewal/docs/DEMO_GUIDE.md) — Step-by-step live walkthrough, duplicate replay, and `--live-change` instructions
- [Requirements Audit & Traceability Matrix](Renewal/docs/REQUIREMENTS_AUDIT.md) — Phase 0 baseline audit and `REQ-01`..`REQ-12` traceability
- [Final Audit Report](Renewal/docs/FINAL_AUDIT_REPORT.md) — End-to-end Phase 9 verification, defect resolutions, security/privacy checks, and submission-readiness assessment

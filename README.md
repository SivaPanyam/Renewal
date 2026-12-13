# WorkElate · Participant kit

Choose a challenge and open its team guide. Each challenge stands on its own. All companies, people and records are fictional. Work locally and simulate every action.

## Will Mira catch her bus?

Identify the right rider among 29 active Mira Sens and decide which gate is safe using time-stamped evidence.

*Note: The Mira challenge folder (`Mira/`) is not included in this repository.*

## Are the 12 buses booked?

Help Leena decide what to do about a missed follow-up, a disputed price and 12 buses before 5 pm.

[Story PDF](Renewal/WorkElate-The-5pm-Decision.pdf) · [Team guide](Renewal/README.md) · [Data and scoring](Renewal/GUIDE.md) · [Submission template](Renewal/SUBMISSION.md)

## Getting started

Extract the full archive. Open a terminal in your challenge folder. The guide gives the commands for the 1,000-person pilot and 10,000-person rollout. Use any language for your entry. The optional starter and local checker run with Python 3.9 or later using only the standard library.

---

## Renewal Track — Solution Overview & Quick Start

Offline, deterministic, Python 3.9+ stdlib-only implementation (`Renewal/solve.py`, `Renewal/agent.py`, `Renewal/bench.py`) verified on both the 1,000-person pilot (`121/121`, `605/605` groups, `20.00/20 PASS`) and 10,000-person rollout (`1,201/1,201`, `6,005/6,005` groups, `20.00/20 PASS`) for a combined `40.00/40 PASS`, plus `83/83` automated `unittest` checks across 14 test modules.

- **Checker Isolation:** `checks.jsonl` is never read by `Renewal/solve.py`, `Renewal/agent.py`, or `Renewal/bench.py` (verified in `Renewal/tests/test_business_rules_matrix.py` on copied folders omitting `checks.jsonl`).
- **CI Matrix:** [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on `ubuntu-24.04` across Python `3.9–3.12` — **PASS** across Python `3.9`, `3.10`, `3.11`, and `3.12` on commit `559bc5f1d0786739510d9a47f2c9082afb1bd4ce` ([GitHub Actions run 49085571438](https://github.com/SivaPanyam/Renewal/actions/runs/49085571438); this documentation-only update commit will need a fresh CI check on push).

### Quick-start commands (from repository root)

```powershell
# 1. Run deterministic solver with strict UTF-8 output and verify via official checker
python Renewal/solve.py Renewal/data/1000/renewal -o Renewal/pilot.jsonl
python Renewal/check.py renewal 1000 Renewal/pilot.jsonl

python Renewal/solve.py Renewal/data/10000/renewal -o Renewal/rollout.jsonl
python Renewal/check.py renewal 10000 Renewal/rollout.jsonl

# 2. Run chronological walkthrough, duplicate replay, and live-change demo
python Renewal/agent.py Renewal/data/1000/renewal --task x79d7179279ab --org TW --demo-all

# 3. Run automated regression, invariance, and tolerant-mode test suite (83/83 tests)
python -m unittest discover -s Renewal/tests -v

# 4. Run full-workload and incremental performance benchmarks (writes Renewal/results/*.json)
python Renewal/bench.py
```

### Documentation & Verification Artifacts

- [Submission Report](Renewal/SUBMISSION.md) — Architecture, official scores, Phase 12 3-run full-workload, process-to-file & 5-category incremental benchmarks, Phase 10–11 hardening & ambiguity resolutions, and reproduction steps
- [Judge Demo Guide](Renewal/docs/DEMO_GUIDE.md) — Step-by-step live walkthrough, duplicate replay, and `--live-change` (VP pause & resume) instructions
- [Requirements Audit & Traceability Matrix](Renewal/docs/REQUIREMENTS_AUDIT.md) — Phase 0 baseline audit, `REQ-01`..`REQ-12` traceability, and Phase 10–13 extensions
- [Final Audit Report](Renewal/docs/FINAL_AUDIT_REPORT.md) — End-to-end verification, defect resolutions, security/privacy checks, and submission-readiness assessment

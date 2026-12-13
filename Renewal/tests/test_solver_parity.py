"""Tests for solver parity between answer() and answer_naive() on official datasets and synthetic fixtures."""
from __future__ import annotations

import json
import os
import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


class TestSolverParity(unittest.TestCase):
    def test_synthetic_expected_dict_parity(self) -> None:
        tables = helpers.make_base_tables()
        tables["mail"].append(
            helpers.make_mail(
                "m_hold",
                at="2026-12-14T13:45+05:30",
                sender="owner@acme.example",
                to="desk@vendor.example",
                body="HOLD LOT-12 / night shift",
                delivery="delivered",
            )
        )
        q_ok = helpers.make_question("q_ok", at="2026-12-14T14:00+05:30")
        q_denied = helpers.make_question("q_denied", viewer="st_owner", at="2026-12-14T14:00+05:30")

        expected_ok = {
            "agreement": {
                "source": "doc_ag1",
                "riders": ["doc_am1"],
                "lot": "LOT-12",
                "desk": "desk@vendor.example",
                "cutoff": "2026-12-14T17:00+05:30",
                "original": 1200000,
                "current": 1320000,
            },
            "price": {
                "quote": "doc_q1",
                "letter": "m_q1",
                "annual": 1344000,
                "increase": 24000,
                "bps": 182,
                "year_one": 1394000,
            },
            "approval": {
                "instruction": None,
                "paused": False,
                "policy": "pol1",
                "vp": "so_vp1",
                "finance": "so_fin1",
                "over_limit": False,
                "cleared": True,
            },
            "followup": {
                "owner": "st_owner",
                "handoff": None,
                "due": "2026-12-14T15:30+05:30",
                "state": "kept",
                "receipt": "m_hold",
            },
            "next": {
                "action": "closed",
                "reminder": "cancel",
                "ring": None,
                "ledger": "rem1",
            },
        }
        expected_denied = {g: None for g in solve.GROUPS}

        ctx = solve.prepare(tables)
        deduped = solve._dedupe_tables(tables)
        self.assertEqual(solve.answer(q_ok, ctx), expected_ok)
        self.assertEqual(solve.answer_naive(q_ok, deduped), expected_ok)
        self.assertEqual(solve.answer(q_denied, ctx), expected_denied)
        self.assertEqual(solve.answer_naive(q_denied, deduped), expected_denied)

    def test_1000_dataset_full_parity(self) -> None:
        folder = helpers.RENEWAL_DIR / "data" / "1000" / "renewal"
        tables = solve.load_tables(folder)
        questions = solve.load_questions(folder)
        self.assertEqual(len(questions), 121)

        ctx = solve.prepare(tables)
        deduped = solve._dedupe_tables(tables)
        for q in questions:
            res_idx = solve.answer(q, ctx)
            res_naive = solve.answer_naive(q, deduped)
            self.assertEqual(res_idx, res_naive, f"Mismatch on 1000 question {q['id']}")

    def test_10000_dataset_indexed_and_parity(self) -> None:
        folder = helpers.RENEWAL_DIR / "data" / "10000" / "renewal"
        tables = solve.load_tables(folder)
        questions = solve.load_questions(folder)
        self.assertEqual(len(questions), 1201)

        ctx = solve.prepare(tables)
        deduped = solve._dedupe_tables(tables)

        # Validate all 1,201 indexed answers serialize cleanly
        for q in questions:
            res_idx = solve.answer(q, ctx)
            self.assertEqual(set(res_idx.keys()), set(solve.GROUPS))
            json.dumps(res_idx, allow_nan=False)

        if os.environ.get("RENEWAL_FULL_PARITY") == "1":
            sample = questions
        else:
            # Deterministic 100-question stratified sample across 1,201 questions
            indices = [int(i * (len(questions) - 1) / 99) for i in range(100)]
            sample = [questions[idx] for idx in indices]

        for q in sample:
            self.assertEqual(
                solve.answer(q, ctx),
                solve.answer_naive(q, deduped),
                f"Mismatch on 10000 question {q['id']}",
            )


if __name__ == "__main__":
    unittest.main()

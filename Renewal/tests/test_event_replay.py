"""Tests for live event replay, duplicate idempotency, conflict detection, and incremental parity."""
from __future__ import annotations

import copy
import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


class TestEventReplay(unittest.TestCase):
    def test_identical_duplicate_replay_is_idempotent(self) -> None:
        tables = helpers.make_base_tables()
        q = helpers.make_question()
        ctx = solve.prepare(tables)
        solve.register_questions(ctx, [q])
        baseline = solve.answer(q, ctx)

        dup_rec = copy.deepcopy(tables["documents"][1])  # doc_am1
        res = solve.apply_event(ctx, "documents", dup_rec)
        self.assertTrue(res["duplicate"])
        self.assertEqual(res["affected_tasks"], [])
        self.assertEqual(res["affected_questions"], [])
        self.assertEqual(solve.answer(q, ctx), baseline)

    def test_conflicting_duplicate_raises_value_error_without_mutation(self) -> None:
        tables = helpers.make_base_tables()
        q = helpers.make_question()
        ctx = solve.prepare(tables)
        solve.register_questions(ctx, [q])
        baseline = solve.answer(q, ctx)
        table_len_before = len(ctx.tables["documents"])

        conflict_rec = copy.deepcopy(tables["documents"][1])
        conflict_rec["text"] = helpers.make_amendment_text(
            series="A",
            standby_line="Standby vehicles | INR 99,000 | month",
        )
        with self.assertRaises(ValueError):
            solve.apply_event(ctx, "documents", conflict_rec)

        self.assertEqual(len(ctx.tables["documents"]), table_len_before)
        self.assertEqual(solve.answer(q, ctx), baseline)

    def test_incremental_apply_event_matches_full_rebuild_across_all_scenarios(self) -> None:
        base = helpers.make_base_tables(include_amendment=False, include_quote=False, include_signoffs=False, include_reminder=False)
        q = helpers.make_question("q1", at="2026-12-14T15:00+05:30")
        ctx = solve.prepare(helpers.clone_tables(base))
        solve.register_questions(ctx, [q])
        full_tables = helpers.clone_tables(base)

        events: list[tuple[str, dict]] = [
            # 1. Retroactive historical amendment
            (
                "documents",
                helpers.make_doc(
                    "doc_am_hist",
                    at="2026-12-10T10:00+05:30",
                    kind="amendment",
                    parent="doc_ag1",
                    status="signed",
                    effective="2026-12-11T10:00+05:30",
                    series="A",
                ),
            ),
            # 2. Quotation + mail provenance
            (
                "documents",
                helpers.make_doc(
                    "doc_q1",
                    at="2026-12-14T10:00+05:30",
                    kind="quotation",
                    parent="doc_ag1",
                    status="issued",
                    effective="2026-12-14T10:00+05:30",
                    revision=1,
                    lot="LOT-12",
                ),
            ),
            ("mail", helpers.make_mail("m_q1", at="2026-12-14T10:05+05:30", files=["doc_q1"])),
            # 3. Signoffs
            ("signoffs", helpers.make_signoff("so_vp", at="2026-12-14T11:00+05:30", quote="doc_q1", by="st_vp", decision="approved")),
            ("signoffs", helpers.make_signoff("so_fin", at="2026-12-14T11:05+05:30", quote="doc_q1", by="st_fin", decision="cleared")),
            # 4. VP Pause & resume chat
            ("chat", helpers.make_chat("ch_pause", at="2026-12-14T11:15+05:30", writer="st_vp", text="Pause supplier contact", link="t1")),
            ("chat", helpers.make_chat("ch_resume", at="2026-12-14T11:20+05:30", writer="st_vp", text="Resume contact", link="t1")),
            # 5. Reminder + handoff
            ("reminders", helpers.make_reminder("rem1", at="2026-12-14T11:25+05:30", owner="st_owner")),
            ("handoffs", helpers.make_handoff("ho1", at="2026-12-14T12:00+05:30", to="st_backup", status="accepted")),
            # 6. Retroactive handoff before ho1
            ("handoffs", helpers.make_handoff("ho0", at="2026-12-14T11:30+05:30", to="st_lead", status="accepted")),
            # 7. Receipt mail
            (
                "mail",
                helpers.make_mail(
                    "m_hold",
                    at="2026-12-14T12:30+05:30",
                    sender="backup@acme.example",
                    to="desk@vendor.example",
                    body="HOLD LOT-12 / confirmed",
                    delivery="delivered",
                ),
            ),
            # 8. Access revoke and re-grant
            ("access", helpers.make_access("acc_rev", at="2026-12-14T13:00+05:30", state="revoke")),
            ("access", helpers.make_access("acc_re", at="2026-12-14T13:30+05:30", state="grant")),
        ]

        for table, rec in events:
            ev_res = solve.apply_event(ctx, table, copy.deepcopy(rec))
            self.assertFalse(ev_res["duplicate"])
            self.assertIn("t1", ev_res["affected_tasks"])
            self.assertIn("q1", ev_res["affected_questions"])
            full_tables[table].append(copy.deepcopy(rec))

            rebuilt = solve.prepare(full_tables)
            self.assertEqual(solve.answer(q, ctx), solve.answer(q, rebuilt))
            self.assertEqual(solve.answer(q, ctx), solve.answer_naive(q, solve._dedupe_tables(full_tables)))


if __name__ == "__main__":
    unittest.main()

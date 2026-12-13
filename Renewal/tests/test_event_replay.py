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


class TestLiveEventVerification(unittest.TestCase):
    """Phase 3 verification of all 10 live-event scenarios against full context rebuilds."""

    @staticmethod
    def _build_multi_room_context(
        *,
        include_amendment: bool = True,
        include_quote: bool = True,
        include_signoffs: bool = True,
        include_handoff: bool = False,
        include_reminder: bool = True,
        include_chat: bool = False,
    ) -> tuple[dict[str, list[dict]], solve.Context, list[dict]]:
        tables = helpers.make_base_tables(
            include_amendment=include_amendment,
            include_quote=include_quote,
            include_signoffs=include_signoffs,
            include_handoff=include_handoff,
            include_reminder=include_reminder,
            include_chat=include_chat,
        )
        # Second room R2 in the same org to verify cross-room isolation and non-affected questions.
        tables["access"].append(
            helpers.make_access("acc_r2", room="R2", at="2026-12-14T08:00+05:30", viewer="st_lead", state="grant")
        )
        tables["documents"].append(
            helpers.make_doc(
                "doc_ag2",
                room="R2",
                at="2026-12-01T10:00+05:30",
                kind="agreement",
                docket="dk2",
                parent=None,
                status="signed",
                effective="2026-12-02T10:00+05:30",
                text=helpers.make_agreement_text(lot="LOT-99"),
            )
        )
        tables["tasks"].append(
            helpers.make_task(
                "t2",
                room="R2",
                at="2026-12-14T09:00+05:30",
                source="doc_ag2",
                origin="m_origin_r2",
                owner="st_owner",
                due="2026-12-14T16:00+05:30",
            )
        )
        questions = [
            helpers.make_question("q_lead_early", viewer="st_lead", task="t1", at="2026-12-14T12:00+05:30"),
            helpers.make_question("q_lead_main", viewer="st_lead", task="t1", at="2026-12-14T14:30+05:30"),
            helpers.make_question("q_backup_main", viewer="st_backup", task="t1", at="2026-12-14T14:30+05:30"),
            helpers.make_question("q_other_room", viewer="st_lead", task="t2", at="2026-12-14T14:30+05:30"),
        ]
        ctx = solve.prepare(helpers.clone_tables(tables))
        solve.register_questions(ctx, questions)
        return tables, ctx, questions

    def _verify_live_event(
        self,
        tables: dict[str, list[dict]],
        ctx: solve.Context,
        questions: list[dict],
        table: str,
        event: dict,
        *,
        expect_answer_change: bool = True,
    ) -> dict[str, dict]:
        before_answers = {q["id"]: solve.answer(q, ctx) for q in questions}

        res = solve.apply_event(ctx, table, copy.deepcopy(event))
        self.assertFalse(res["duplicate"])
        self.assertFalse(res["conflict"])
        self.assertTrue(res["affected_questions"], f"Expected non-empty affected_questions for {table}:{event['id']}")

        tables[table].append(copy.deepcopy(event))
        rebuilt = solve.prepare(copy.deepcopy(tables))
        rebuilt_answers = {q["id"]: solve.answer(q, rebuilt) for q in questions}

        changed_ids = {qid for qid in before_answers if rebuilt_answers[qid] != before_answers[qid]}
        if expect_answer_change:
            self.assertTrue(changed_ids, f"Expected at least one question answer to change for {table}:{event['id']}")
        self.assertTrue(
            changed_ids.issubset(set(res["affected_questions"])),
            f"Under-invalidation for {table}:{event['id']}: changed={changed_ids}, affected={res['affected_questions']}",
        )

        # Recompute affected questions and verify full parity across ALL questions in context.
        recomputed = dict(before_answers)
        affected_set = set(res["affected_questions"])
        for q in questions:
            if q["id"] in affected_set:
                recomputed[q["id"]] = solve.answer(q, ctx)
        self.assertEqual(recomputed, rebuilt_answers)
        self.assertEqual({q["id"]: solve.answer(q, ctx) for q in questions}, rebuilt_answers)

        # Replay the identical event a second time and verify strict idempotency.
        counts_before_dup = {t: len(ctx.tables[t]) for t in solve.TABLES}
        seen_before_dup = {t: len(ctx.seen[t]) for t in solve.TABLES}
        dup_res = solve.apply_event(ctx, table, copy.deepcopy(event))
        self.assertTrue(dup_res["duplicate"])
        self.assertFalse(dup_res["conflict"])
        self.assertEqual(dup_res["affected_tasks"], [])
        self.assertEqual(dup_res["affected_questions"], [])
        self.assertEqual({t: len(ctx.tables[t]) for t in solve.TABLES}, counts_before_dup)
        self.assertEqual({t: len(ctx.seen[t]) for t in solve.TABLES}, seen_before_dup)
        self.assertEqual({q["id"]: solve.answer(q, ctx) for q in questions}, rebuilt_answers)
        return rebuilt_answers

    def test_01_access_grant_and_revocation(self) -> None:
        tables, ctx, questions = self._build_multi_room_context()

        # Grant access to st_backup on R1.
        grant_ev = helpers.make_access(
            "acc_backup_grant",
            room="R1",
            at="2026-12-14T10:30+05:30",
            viewer="st_backup",
            state="grant",
        )
        granted = self._verify_live_event(tables, ctx, questions, "access", grant_ev)
        self.assertIsNotNone(granted["q_backup_main"]["agreement"])

        # Revoke access from st_lead on R1 after q_lead_early (12:00) and before q_lead_main (14:30).
        revoke_ev = helpers.make_access(
            "acc_lead_revoke",
            room="R1",
            at="2026-12-14T13:00+05:30",
            viewer="st_lead",
            state="revoke",
        )
        revoked = self._verify_live_event(tables, ctx, questions, "access", revoke_ev)
        self.assertIsNone(revoked["q_lead_main"]["agreement"])
        self.assertIsNotNone(revoked["q_lead_early"]["agreement"])
        self.assertIsNotNone(revoked["q_other_room"]["agreement"])

    def test_02_agreement_amendment(self) -> None:
        tables, ctx, questions = self._build_multi_room_context(include_amendment=False)
        amend_ev = helpers.make_doc(
            "doc_am1",
            room="R1",
            at="2026-12-10T10:00+05:30",
            kind="amendment",
            docket="dk1",
            parent="doc_ag1",
            status="signed",
            effective="2026-12-11T10:00+05:30",
            series="A",
            text=helpers.make_amendment_text(series="A", standby_line="Standby vehicles | INR 10,000 | month"),
        )
        after = self._verify_live_event(tables, ctx, questions, "documents", amend_ev)
        self.assertEqual(after["q_lead_main"]["agreement"]["riders"], ["doc_am1"])
        self.assertEqual(after["q_lead_main"]["agreement"]["current"], 1320000)

    def test_03_supplier_quotation_and_supporting_email(self) -> None:
        tables, ctx, questions = self._build_multi_room_context(include_quote=False, include_signoffs=False)

        # 3a. Quotation document arrives first (no supporting supplier mail yet -> price stays None).
        quote_ev = helpers.make_doc(
            "doc_q1",
            room="R1",
            at="2026-12-14T10:00+05:30",
            kind="quotation",
            author=None,
            docket="dk1",
            parent="doc_ag1",
            status="issued",
            effective="2026-12-14T10:00+05:30",
            revision=1,
            lot="LOT-12",
            access_ends=None,
        )
        after_quote = self._verify_live_event(
            tables, ctx, questions, "documents", quote_ev, expect_answer_change=False
        )
        self.assertIsNone(after_quote["q_lead_main"]["price"])

        # 3b. Supporting email from authorized supplier arrives -> price becomes active.
        mail_ev = helpers.make_mail(
            "m_q1",
            room="R1",
            at="2026-12-14T10:05+05:30",
            sender="supplier@vendor.example",
            to="lead@acme.example",
            body="Attached revision 1.",
            delivery="received",
            files=["doc_q1"],
        )
        after_mail = self._verify_live_event(tables, ctx, questions, "mail", mail_ev)
        self.assertEqual(after_mail["q_lead_main"]["price"]["quote"], "doc_q1")
        self.assertEqual(after_mail["q_lead_main"]["price"]["letter"], "m_q1")

        # 3c. Higher-revision quotation arriving after mail for rev 2 is already present updates price directly.
        pre_mail_r2 = helpers.make_mail(
            "m_q2",
            room="R1",
            at="2026-12-14T10:25+05:30",
            sender="supplier@vendor.example",
            to="lead@acme.example",
            body="Attached revision 2.",
            delivery="received",
            files=["doc_q2"],
        )
        self._verify_live_event(tables, ctx, questions, "mail", pre_mail_r2, expect_answer_change=False)
        quote_r2 = helpers.make_doc(
            "doc_q2",
            room="R1",
            at="2026-12-14T10:20+05:30",
            kind="quotation",
            author=None,
            docket="dk1",
            parent="doc_ag1",
            status="issued",
            effective="2026-12-14T10:20+05:30",
            revision=2,
            lot="LOT-12",
            access_ends=None,
            text=helpers.make_quote_text(lot="LOT-12", fleet_line="Fleet | INR 11,50,000 | year"),
        )
        after_r2 = self._verify_live_event(tables, ctx, questions, "documents", quote_r2)
        self.assertEqual(after_r2["q_lead_main"]["price"]["quote"], "doc_q2")
        self.assertEqual(after_r2["q_lead_main"]["price"]["letter"], "m_q2")

    def test_04_vp_and_finance_signoffs(self) -> None:
        tables, ctx, questions = self._build_multi_room_context(include_signoffs=False)

        vp_ev = helpers.make_signoff(
            "so_vp1",
            room="R1",
            at="2026-12-14T11:00+05:30",
            quote="doc_q1",
            by="st_vp",
            decision="approved",
        )
        after_vp = self._verify_live_event(tables, ctx, questions, "signoffs", vp_ev)
        self.assertEqual(after_vp["q_lead_main"]["approval"]["vp"], "so_vp1")
        self.assertFalse(after_vp["q_lead_main"]["approval"]["cleared"])

        fin_ev = helpers.make_signoff(
            "so_fin1",
            room="R1",
            at="2026-12-14T11:05+05:30",
            quote="doc_q1",
            by="st_fin",
            decision="cleared",
        )
        after_fin = self._verify_live_event(tables, ctx, questions, "signoffs", fin_ev)
        self.assertEqual(after_fin["q_lead_main"]["approval"]["finance"], "so_fin1")
        self.assertTrue(after_fin["q_lead_main"]["approval"]["cleared"])
        self.assertEqual(after_fin["q_lead_main"]["next"]["action"], "review_price")

    def test_05_ownership_handoff(self) -> None:
        tables, ctx, questions = self._build_multi_room_context(include_handoff=False)
        ho_ev = helpers.make_handoff(
            "ho1",
            room="R1",
            at="2026-12-14T11:30+05:30",
            task="t1",
            to="st_backup",
            status="accepted",
        )
        after = self._verify_live_event(tables, ctx, questions, "handoffs", ho_ev)
        self.assertEqual(after["q_lead_main"]["followup"]["owner"], "st_backup")
        self.assertEqual(after["q_lead_main"]["followup"]["handoff"], "ho1")
        self.assertEqual(after["q_lead_main"]["next"]["reminder"], "replace")

    def test_06_valid_reservation_receipt(self) -> None:
        tables, ctx, questions = self._build_multi_room_context(include_handoff=True)
        receipt_ev = helpers.make_mail(
            "m_hold",
            room="R1",
            at="2026-12-14T12:30+05:30",
            sender="backup@acme.example",
            to="desk@vendor.example",
            body="HOLD LOT-12 / confirmed",
            delivery="delivered",
            files=[],
        )
        after = self._verify_live_event(tables, ctx, questions, "mail", receipt_ev)
        self.assertEqual(after["q_lead_main"]["followup"]["state"], "kept")
        self.assertEqual(after["q_lead_main"]["followup"]["receipt"], "m_hold")
        self.assertEqual(after["q_lead_main"]["next"]["action"], "closed")
        self.assertEqual(after["q_lead_main"]["next"]["reminder"], "cancel")
        self.assertEqual(after["q_lead_early"]["followup"]["state"], "open")

    def test_07_reminder_update(self) -> None:
        tables, ctx, questions = self._build_multi_room_context(include_reminder=False)
        rem_ev = helpers.make_reminder(
            "rem_live",
            room="R1",
            at="2026-12-14T11:45+05:30",
            task="t1",
            owner="st_owner",
            due="2026-12-14T15:15+05:30",
            status="open",
        )
        after = self._verify_live_event(tables, ctx, questions, "reminders", rem_ev)
        self.assertEqual(after["q_lead_main"]["next"]["reminder"], "keep")
        self.assertEqual(after["q_lead_main"]["next"]["ledger"], "rem_live")

    def test_08_retroactive_historical_events(self) -> None:
        # 8a. Retroactive earlier handoff affecting then_owner() at an existing receipt timestamp.
        tables, ctx, questions = self._build_multi_room_context(include_handoff=False)
        tables["handoffs"].append(
            helpers.make_handoff(
                "ho_late",
                room="R1",
                at="2026-12-14T13:00+05:30",
                task="t1",
                to="st_lead",
                status="accepted",
            )
        )
        # At 12:30, st_backup is NOT yet owner (ho_late is at 13:00), so m_hold is initially ignored.
        tables["mail"].append(
            helpers.make_mail(
                "m_hold_retro",
                room="R1",
                at="2026-12-14T12:30+05:30",
                sender="backup@acme.example",
                to="desk@vendor.example",
                body="HOLD LOT-12 / early",
                delivery="delivered",
                files=[],
            )
        )
        ctx = solve.prepare(helpers.clone_tables(tables))
        solve.register_questions(ctx, questions)
        self.assertIsNone(solve.answer(questions[1], ctx)["followup"]["receipt"])

        retro_handoff = helpers.make_handoff(
            "ho_early",
            room="R1",
            at="2026-12-14T11:30+05:30",
            task="t1",
            to="st_backup",
            status="accepted",
        )
        after_ho = self._verify_live_event(tables, ctx, questions, "handoffs", retro_handoff)
        self.assertEqual(after_ho["q_lead_main"]["followup"]["receipt"], "m_hold_retro")
        self.assertEqual(after_ho["q_lead_main"]["followup"]["state"], "kept")
        self.assertEqual(after_ho["q_lead_main"]["followup"]["handoff"], "ho_late")

        # 8b. Retroactive earlier amendment (new series B prior to existing series A).
        retro_amend = helpers.make_doc(
            "doc_am_b_hist",
            room="R1",
            at="2026-12-08T10:00+05:30",
            kind="amendment",
            docket="dk1",
            parent="doc_ag1",
            status="signed",
            effective="2026-12-09T10:00+05:30",
            series="B",
            text=helpers.make_amendment_text(
                series="B",
                standby_line=None,
                credit_line="Service credit | INR 5,000 | month",
            ),
        )
        after_am = self._verify_live_event(tables, ctx, questions, "documents", retro_amend)
        self.assertEqual(set(after_am["q_lead_main"]["agreement"]["riders"]), {"doc_am1", "doc_am_b_hist"})
        self.assertEqual(after_am["q_lead_main"]["agreement"]["current"], 1260000)

    def test_09_identical_duplicate_replay_across_tables(self) -> None:
        tables, ctx, questions = self._build_multi_room_context(include_handoff=True, include_chat=True)
        baseline_answers = {q["id"]: solve.answer(q, ctx) for q in questions}
        counts_before = {t: len(ctx.tables[t]) for t in solve.TABLES}
        seen_before = {t: len(ctx.seen[t]) for t in solve.TABLES}
        keys_before = {t: len(ctx.records_by_key[t]) for t in solve.TABLES}

        for table in solve.TABLES:
            self.assertTrue(tables[table], f"Fixture table {table} must be non-empty")
            dup_rec = copy.deepcopy(tables[table][0])
            res = solve.apply_event(ctx, table, dup_rec)
            self.assertTrue(res["duplicate"], f"Expected duplicate=True for {table}")
            self.assertFalse(res["conflict"])
            self.assertEqual(res["affected_tasks"], [])
            self.assertEqual(res["affected_questions"], [])

        self.assertEqual({t: len(ctx.tables[t]) for t in solve.TABLES}, counts_before)
        self.assertEqual({t: len(ctx.seen[t]) for t in solve.TABLES}, seen_before)
        self.assertEqual({t: len(ctx.records_by_key[t]) for t in solve.TABLES}, keys_before)
        self.assertEqual({q["id"]: solve.answer(q, ctx) for q in questions}, baseline_answers)

    def test_10_conflicting_duplicate_handling_across_tables(self) -> None:
        tables, ctx, questions = self._build_multi_room_context(include_handoff=True, include_chat=True)
        baseline_answers = {q["id"]: solve.answer(q, ctx) for q in questions}
        snapshot_tables = copy.deepcopy(ctx.tables)
        snapshot_seen = {t: set(ctx.seen[t]) for t in solve.TABLES}
        snapshot_records = copy.deepcopy(ctx.records_by_key)

        mutations: dict[str, dict] = {
            "access": {"state": "revoke"},
            "chat": {"text": "Mutated chat text"},
            "documents": {"status": "draft"},
            "handoffs": {"status": "proposed"},
            "mail": {"body": "Mutated mail body"},
            "policy": {"max_bps": 9999},
            "reminders": {"status": "closed"},
            "signoffs": {"decision": "rejected"},
            "staff": {"role": "vp"},
            "tasks": {"title": "Mutated task title"},
        }

        for table, patch in mutations.items():
            conflict_rec = copy.deepcopy(tables[table][0])
            conflict_rec.update(patch)
            with self.assertRaises(ValueError, msg=f"Expected ValueError for conflicting {table} record"):
                solve.apply_event(ctx, table, conflict_rec)

        self.assertEqual(ctx.tables, snapshot_tables)
        self.assertEqual(ctx.seen, snapshot_seen)
        self.assertEqual(ctx.records_by_key, snapshot_records)
        self.assertEqual({q["id"]: solve.answer(q, ctx) for q in questions}, baseline_answers)


if __name__ == "__main__":
    unittest.main()

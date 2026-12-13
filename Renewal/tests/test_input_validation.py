"""Tests for strict input validation and atomic no-partial-mutation guarantees in apply_event()."""
from __future__ import annotations

import copy
import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


class TestInputValidation(unittest.TestCase):
    def _assert_atomic_failure(self, table: str, bad_record: dict) -> None:
        tables = helpers.make_base_tables()
        q = helpers.make_question()
        ctx = solve.prepare(tables)
        solve.register_questions(ctx, [q])

        seen_snap = copy.deepcopy(ctx.seen)
        tables_snap = copy.deepcopy(ctx.tables)
        answer_snap = solve.answer(q, ctx)

        with self.assertRaises(ValueError):
            solve.apply_event(ctx, table, bad_record)

        self.assertEqual(ctx.seen, seen_snap)
        self.assertEqual(ctx.tables, tables_snap)
        self.assertEqual(solve.answer(q, ctx), answer_snap)

    def test_invalid_table_name_raises_value_error(self) -> None:
        self._assert_atomic_failure("nonexistent_table", {"id": "x1", "org": "ACME"})

    def test_missing_id_org_or_room_raises_value_error(self) -> None:
        self._assert_atomic_failure("chat", {"org": "ACME", "room": "R1", "at": "2026-12-14T12:00+05:30", "writer": "st_vp", "text": "hi"})
        self._assert_atomic_failure("chat", {"id": "ch_no_org", "room": "R1", "at": "2026-12-14T12:00+05:30", "writer": "st_vp", "text": "hi"})
        self._assert_atomic_failure("chat", {"id": "ch_no_room", "org": "ACME", "at": "2026-12-14T12:00+05:30", "writer": "st_vp", "text": "hi"})

    def test_invalid_or_naive_iso_timestamp_atomic_rejection(self) -> None:
        self._assert_atomic_failure(
            "chat",
            helpers.make_chat("ch_bad_ts", at="not-an-iso-timestamp"),
        )
        self._assert_atomic_failure(
            "chat",
            helpers.make_chat("ch_naive_ts", at="2026-12-14T12:00"),
        )

    def test_invalid_files_type_atomic_rejection(self) -> None:
        bad_mail = helpers.make_mail("m_bad_files")
        bad_mail["files"] = "doc_q1"  # type: ignore[assignment]
        self._assert_atomic_failure("mail", bad_mail)

    def test_invalid_revision_type_atomic_rejection(self) -> None:
        bad_quote = helpers.make_doc(
            "doc_q_bad_rev",
            kind="quotation",
            parent="doc_ag1",
            status="issued",
            at="2026-12-14T11:00+05:30",
            effective="2026-12-14T11:00+05:30",
        )
        bad_quote["revision"] = "not-an-int"
        self._assert_atomic_failure("documents", bad_quote)

    def test_agreement_missing_cutoff_atomic_rejection(self) -> None:
        bad_ag = helpers.make_doc(
            "doc_ag_no_cutoff",
            kind="agreement",
            status="signed",
            at="2026-12-14T11:00+05:30",
            effective="2026-12-14T11:00+05:30",
            text=helpers.make_agreement_text(cutoff=None),
        )
        self._assert_atomic_failure("documents", bad_ag)


if __name__ == "__main__":
    unittest.main()

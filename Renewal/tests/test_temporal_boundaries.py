"""Tests for temporal boundaries, timezone equivalence, future-event filtering, and task_at gate."""
from __future__ import annotations

import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


class TestTemporalBoundaries(unittest.TestCase):
    def test_equivalent_offsets_produce_identical_answers(self) -> None:
        tables = helpers.make_base_tables()
        r_ist = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T14:00+05:30"))
        r_utc = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T08:30+00:00"))
        r_z = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T08:30:00Z"))
        self.assertEqual(r_ist, r_utc)
        self.assertEqual(r_ist, r_z)

    def test_events_at_exact_q_at_included_and_future_ignored(self) -> None:
        tables = helpers.make_base_tables(include_amendment=False, include_quote=False, include_reminder=False)
        q_ts = "2026-12-14T12:00+05:30"
        # Amendment, quote, mail, policy, signoff, handoff, chat, reminder all at exact q_at
        tables["documents"].extend(
            [
                helpers.make_doc(
                    "doc_am_exact",
                    at=q_ts,
                    kind="amendment",
                    parent="doc_ag1",
                    status="signed",
                    effective=q_ts,
                    series="A",
                ),
                helpers.make_doc(
                    "doc_q_exact",
                    at=q_ts,
                    kind="quotation",
                    parent="doc_ag1",
                    status="issued",
                    effective=q_ts,
                    revision=1,
                    lot="LOT-12",
                ),
                # Future quote at +1s ignored
                helpers.make_doc(
                    "doc_q_future",
                    at="2026-12-14T12:00:01+05:30",
                    kind="quotation",
                    parent="doc_ag1",
                    status="issued",
                    effective="2026-12-14T12:00:01+05:30",
                    revision=2,
                    lot="LOT-12",
                ),
            ]
        )
        tables["mail"].extend(
            [
                helpers.make_mail("m_exact", at=q_ts, files=["doc_q_exact"]),
                helpers.make_mail("m_future", at="2026-12-14T12:00:01+05:30", files=["doc_q_future"]),
            ]
        )
        tables["signoffs"].extend(
            [
                helpers.make_signoff("so_vp_exact", at=q_ts, quote="doc_q_exact", by="st_vp", decision="approved"),
                helpers.make_signoff("so_fin_exact", at=q_ts, quote="doc_q_exact", by="st_fin", decision="cleared"),
                helpers.make_signoff(
                    "so_fin_future",
                    at="2026-12-14T12:00:01+05:30",
                    quote="doc_q_exact",
                    by="st_fin",
                    decision="rejected",
                ),
            ]
        )
        tables["handoffs"].extend(
            [
                helpers.make_handoff("ho_exact", at=q_ts, to="st_backup", status="accepted"),
                helpers.make_handoff("ho_future", at="2026-12-14T12:00:01+05:30", to="st_vp", status="accepted"),
            ]
        )
        tables["reminders"].append(
            helpers.make_reminder("rem_exact", at=q_ts, owner="st_backup", due="2026-12-14T15:15+05:30", status="open")
        )
        res = helpers.eval_both(tables, helpers.make_question(at=q_ts))
        self.assertEqual(res["agreement"]["riders"], ["doc_am_exact"])
        self.assertEqual(res["price"]["quote"], "doc_q_exact")
        self.assertTrue(res["approval"]["cleared"])
        self.assertEqual(res["followup"]["owner"], "st_backup")
        self.assertEqual(res["next"]["reminder"], "keep")

    def test_question_before_task_creation_returns_all_null(self) -> None:
        tables = helpers.make_base_tables()
        # Access granted at 08:00, task created at 09:00; question asked at 08:30 MUST return all null!
        res = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T08:30+05:30"))
        self.assertEqual(res, {g: None for g in solve.GROUPS})

    def test_retroactively_inserted_historical_events_and_equal_timestamp_determinism(self) -> None:
        tables = helpers.make_base_tables()
        # Insert newer record first, older historical record second
        tables["signoffs"].extend(
            [
                helpers.make_signoff("so_a", at="2026-12-14T12:00+05:30", by="st_vp", decision="rejected"),
                helpers.make_signoff("so_z", at="2026-12-14T12:00+05:30", by="st_vp", decision="approved"),
                helpers.make_signoff("so_old", at="2026-12-14T10:30+05:30", by="st_vp", decision="rejected"),
            ]
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["approval"]["vp"], "so_z")
        self.assertTrue(res["approval"]["cleared"])


if __name__ == "__main__":
    unittest.main()

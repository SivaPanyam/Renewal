"""Tests for policy selection, sign-offs, exact rational BPS limits, and VP pause chats."""
from __future__ import annotations

import unittest

try:
    from . import helpers
except ImportError:
    import helpers


class TestApproval(unittest.TestCase):
    def test_latest_policy_and_superseded_decisions(self) -> None:
        tables = helpers.make_base_tables()
        tables["policy"].append(
            helpers.make_policy("pol2", at="2026-12-10T10:00+05:30", max_bps=600, year_one_limit=2000000)
        )
        # Finance later revokes/rejects clearance
        tables["signoffs"].append(
            helpers.make_signoff("so_fin2", at="2026-12-14T11:30+05:30", by="st_fin", decision="rejected")
        )
        res = helpers.eval_both(tables, helpers.make_question())
        ap = res["approval"]
        self.assertEqual(ap["policy"], "pol2")
        self.assertEqual(ap["finance"], "so_fin2")
        self.assertFalse(ap["cleared"])

    def test_unauthorized_approver_and_wrong_quote_ignored(self) -> None:
        tables = helpers.make_base_tables(include_signoffs=False)
        tables["signoffs"].extend(
            [
                helpers.make_signoff("so_wrong_vp", by="st_backup", quote="doc_q1", decision="approved"),
                helpers.make_signoff("so_wrong_q", by="st_vp", quote="doc_q_other", decision="approved"),
                helpers.make_signoff("so_fin1", by="st_fin", quote="doc_q1", decision="cleared"),
            ]
        )
        res = helpers.eval_both(tables, helpers.make_question())
        ap = res["approval"]
        self.assertIsNone(ap["vp"])
        self.assertEqual(ap["finance"], "so_fin1")
        self.assertFalse(ap["cleared"])

    def test_exact_rational_bps_threshold_vs_rounded_bps(self) -> None:
        # current = 1,200,000 + 0 = 1,200,000; max_bps = 500 -> exact 5% = +60,000.
        # Choose annual = 1,260,005 -> increase = +60,005 -> exact = 500.00416 bps (rounds to 500!),
        # yet 10000 * 60005 = 600,050,000 > 500 * 1,200,000 = 600,000,000 -> over_limit MUST be True!
        tables = helpers.make_base_tables(include_amendment=False)
        for d in tables["documents"]:
            if d["id"] == "doc_q1":
                d["text"] = helpers.make_quote_text(
                    fleet_line="Fleet | INR 12,60,005 | year",
                    dispatch_line=None,
                    mobilisation_line=None,
                )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["price"]["bps"], 500)
        self.assertTrue(res["approval"]["over_limit"])
        # VP only said "approved", not "exception" -> not cleared!
        self.assertFalse(res["approval"]["cleared"])

        # Add VP exception -> cleared
        tables["signoffs"].append(
            helpers.make_signoff("so_vp_exc", at="2026-12-14T11:30+05:30", by="st_vp", decision="exception")
        )
        res2 = helpers.eval_both(tables, helpers.make_question())
        self.assertTrue(res2["approval"]["cleared"])

    def test_exact_equality_on_max_bps_and_year_one_limit(self) -> None:
        tables = helpers.make_base_tables(include_amendment=False)
        # current = 1,200,000; 500 bps = 60,000; annual = 1,260,000; mob = 240,000 -> year_one = 1,500,000
        for d in tables["documents"]:
            if d["id"] == "doc_q1":
                d["text"] = helpers.make_quote_text(
                    fleet_line="Fleet | INR 12,60,000 | year",
                    dispatch_line=None,
                    mobilisation_line="Mobilisation | INR 2,40,000 | once",
                )
        res_eq = helpers.eval_both(tables, helpers.make_question())
        self.assertFalse(res_eq["approval"]["over_limit"])
        self.assertTrue(res_eq["approval"]["cleared"])

        # Exceed year_one_limit by 1 INR -> over_limit True
        for d in tables["documents"]:
            if d["id"] == "doc_q1":
                d["text"] = helpers.make_quote_text(
                    fleet_line="Fleet | INR 12,60,000 | year",
                    dispatch_line=None,
                    mobilisation_line="Mobilisation | INR 2,40,001 | once",
                )
        res_over = helpers.eval_both(tables, helpers.make_question())
        self.assertTrue(res_over["approval"]["over_limit"])
        self.assertFalse(res_over["approval"]["cleared"])

    def test_vp_exception_works_within_limit_and_finance_must_be_cleared(self) -> None:
        tables = helpers.make_base_tables(include_signoffs=False)
        tables["signoffs"].extend(
            [
                helpers.make_signoff("so_vp", by="st_vp", decision="exception"),
                helpers.make_signoff("so_fin", by="st_fin", decision="approved"),  # must be "cleared"
            ]
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertFalse(res["approval"]["over_limit"])
        self.assertFalse(res["approval"]["cleared"])

        tables["signoffs"].append(
            helpers.make_signoff("so_fin2", at="2026-12-14T11:10+05:30", by="st_fin", decision="cleared")
        )
        res2 = helpers.eval_both(tables, helpers.make_question())
        self.assertTrue(res2["approval"]["cleared"])

    def test_vp_pause_chat_replacement_wrong_vp_and_chat_never_approves(self) -> None:
        tables = helpers.make_base_tables(include_signoffs=False)
        tables["staff"].append(helpers.make_staff("st_other_vp", role="vp"))
        tables["chat"].extend(
            [
                # Wrong VP chat ignored
                helpers.make_chat(
                    "ch_wrong_vp",
                    at="2026-12-14T11:00+05:30",
                    writer="st_other_vp",
                    text="Pause supplier contact immediately.",
                    link="t1",
                ),
                # Policy VP chat on wrong task ignored
                helpers.make_chat(
                    "ch_wrong_task",
                    at="2026-12-14T11:05+05:30",
                    writer="st_vp",
                    text="Pause supplier contact for other task.",
                    link="t_other",
                ),
                # Policy VP chat approving in text does NOT approve price
                helpers.make_chat(
                    "ch_chat_approve",
                    at="2026-12-14T11:10+05:30",
                    writer="st_vp",
                    text="Approved. Go ahead with price.",
                    link="t1",
                ),
            ]
        )
        res1 = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res1["approval"]["instruction"], "ch_chat_approve")
        self.assertFalse(res1["approval"]["paused"])
        self.assertFalse(res1["approval"]["cleared"])

        # Policy VP pauses contact
        tables["chat"].append(
            helpers.make_chat(
                "ch_pause",
                at="2026-12-14T12:00+05:30",
                writer="st_vp",
                text="  Pause supplier contact until audit.",
                link="t1",
            )
        )
        res2 = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res2["approval"]["instruction"], "ch_pause")
        self.assertTrue(res2["approval"]["paused"])
        self.assertEqual(res2["next"]["action"], "pause_contact")

        # Later replacement chat from same VP resumes contact
        tables["chat"].append(
            helpers.make_chat(
                "ch_resume",
                at="2026-12-14T12:30+05:30",
                writer="st_vp",
                text="Resume supplier contact now.",
                link="t1",
            )
        )
        res3 = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res3["approval"]["instruction"], "ch_resume")
        self.assertFalse(res3["approval"]["paused"])


if __name__ == "__main__":
    unittest.main()

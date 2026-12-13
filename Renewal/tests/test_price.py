"""Tests for quotation selection, provenance, access_ends, revisions, and BPS rounding."""
from __future__ import annotations

import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


class TestPrice(unittest.TestCase):
    def test_valid_quote_annualized_and_year_one(self) -> None:
        tables = helpers.make_base_tables()
        res = helpers.eval_both(tables, helpers.make_question())
        pr = res["price"]
        # current = 1,320,000; annual = 1,200,000 + 12,000*12 = 1,344,000; mob = 50,000
        self.assertEqual(pr["quote"], "doc_q1")
        self.assertEqual(pr["letter"], "m_q1")
        self.assertEqual(pr["annual"], 1344000)
        self.assertEqual(pr["increase"], 24000)
        self.assertEqual(pr["bps"], 182)  # 24000 * 10000 / 1320000 = 181.818... -> 182
        self.assertEqual(pr["year_one"], 1394000)

    def test_unauthorized_sender_and_non_received_mail_ignored(self) -> None:
        tables = helpers.make_base_tables(include_signoffs=False)
        tables["mail"] = [
            helpers.make_mail(
                "m_bad_sender",
                sender="imposter@other.example",
                delivery="received",
                files=["doc_q1"],
            ),
            helpers.make_mail(
                "m_bounced",
                sender="supplier@vendor.example",
                delivery="bounced",
                files=["doc_q1"],
            ),
            helpers.make_mail(
                "m_no_file",
                sender="supplier@vendor.example",
                delivery="received",
                files=[],
            ),
        ]
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertIsNone(res["price"])
        self.assertIsNone(res["approval"])

    def test_typed_lot_overrides_misleading_text_and_wrong_parent_ignored(self) -> None:
        tables = helpers.make_base_tables(include_signoffs=False)
        # Replace doc_q1 with wrong typed lot despite LOT-12 in text, plus a wrong-parent quote
        tables["documents"] = [d for d in tables["documents"] if d["id"] != "doc_q1"]
        tables["documents"].extend(
            [
                helpers.make_doc(
                    "doc_q_wrong_lot",
                    at="2026-12-14T10:00+05:30",
                    kind="quotation",
                    parent="doc_ag1",
                    status="issued",
                    effective="2026-12-14T10:00+05:30",
                    revision=5,
                    lot="LOT-OTHER",
                    text=helpers.make_quote_text(lot="LOT-12"),
                ),
                helpers.make_doc(
                    "doc_q_wrong_parent",
                    at="2026-12-14T10:00+05:30",
                    kind="quotation",
                    parent="doc_other_ag",
                    status="issued",
                    effective="2026-12-14T10:00+05:30",
                    revision=6,
                    lot="LOT-12",
                    text=helpers.make_quote_text(lot="LOT-12"),
                ),
            ]
        )
        tables["mail"].append(
            helpers.make_mail("m_bad", files=["doc_q_wrong_lot", "doc_q_wrong_parent"])
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertIsNone(res["price"])

    def test_access_ends_exclusive_boundary(self) -> None:
        tables = helpers.make_base_tables()
        for d in tables["documents"]:
            if d["id"] == "doc_q1":
                d["access_ends"] = "2026-12-14T14:00+05:30"

        # Strictly before access_ends -> allowed
        res_before = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T13:59:59+05:30"))
        self.assertIsNotNone(res_before["price"])

        # At exact access_ends -> blocked (exclusive end)
        res_exact = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T14:00+05:30"))
        self.assertIsNone(res_exact["price"])

    def test_future_quotation_ignored_and_revision_ordering_with_latest_mail(self) -> None:
        tables = helpers.make_base_tables()
        tables["documents"].extend(
            [
                helpers.make_doc(
                    "doc_q2",
                    at="2026-12-14T11:00+05:30",
                    kind="quotation",
                    parent="doc_ag1",
                    status="issued",
                    effective="2026-12-14T11:00+05:30",
                    revision=2,
                    lot="LOT-12",
                    text=helpers.make_quote_text(
                        lot="LOT-12",
                        fleet_line="Fleet | INR 13,20,000 | year",
                        dispatch_line=None,
                        mobilisation_line=None,
                    ),
                ),
                # Future revision 9 must be ignored at 14:00
                helpers.make_doc(
                    "doc_q9_future",
                    at="2026-12-14T14:30+05:30",
                    kind="quotation",
                    parent="doc_ag1",
                    status="issued",
                    effective="2026-12-14T14:30+05:30",
                    revision=9,
                    lot="LOT-12",
                ),
            ]
        )
        tables["mail"].extend(
            [
                helpers.make_mail("m_q2_old", at="2026-12-14T11:05+05:30", sender="SUPPLIER@VENDOR.EXAMPLE", files=["doc_q2"]),
                helpers.make_mail("m_q2_new", at="2026-12-14T11:20+05:30", sender="supplier@vendor.example", files=["doc_q2"]),
                helpers.make_mail("m_q9", at="2026-12-14T14:35+05:30", files=["doc_q9_future"]),
            ]
        )
        res = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T14:00+05:30"))
        self.assertEqual(res["price"]["quote"], "doc_q2")
        self.assertEqual(res["price"]["letter"], "m_q2_new")
        self.assertEqual(res["price"]["increase"], 0)
        self.assertEqual(res["price"]["bps"], 0)

    def test_negative_price_increase_and_round_half_away_from_zero(self) -> None:
        # Direct rounding checks including exact halfway values
        self.assertEqual(solve._round_bps(1001, 20000), 501)    # 500.5 -> 501
        self.assertEqual(solve._round_bps(-1001, 20000), -501)  # -500.5 -> -501
        self.assertEqual(solve._round_bps(1, 20000), 1)         # 0.5 -> 1
        self.assertEqual(solve._round_bps(-1, 20000), -1)       # -0.5 -> -1
        self.assertEqual(solve._round_bps(50049, 1000000), 500) # 500.49 -> 500
        self.assertEqual(solve._round_bps(-50049, 1000000), -500)

        # Negative increase through solver
        tables = helpers.make_base_tables(include_amendment=False)
        for d in tables["documents"]:
            if d["id"] == "doc_q1":
                d["text"] = helpers.make_quote_text(
                    fleet_line="Fleet | INR 11,39,940 | year",
                    dispatch_line=None,
                    mobilisation_line=None,
                )
        res = helpers.eval_both(tables, helpers.make_question())
        # current = 1,200,000, annual = 1,139,940 -> increase = -60,060 -> -500.5 bps -> -501
        self.assertEqual(res["price"]["increase"], -60060)
        self.assertEqual(res["price"]["bps"], -501)

    def test_current_non_positive_guard_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            solve._round_bps(1000, 0)
        with self.assertRaises(ValueError):
            solve._round_bps(1000, -100)


if __name__ == "__main__":
    unittest.main()

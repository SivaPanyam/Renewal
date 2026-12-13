"""Tests for follow-up ownership, historical then_owner(), receipts, and time boundaries."""
from __future__ import annotations

import unittest

try:
    from . import helpers
except ImportError:
    import helpers


class TestFollowup(unittest.TestCase):
    def test_original_owner_and_proposed_handoff_ignored(self) -> None:
        tables = helpers.make_base_tables()
        tables["handoffs"].append(
            helpers.make_handoff("ho_prop", at="2026-12-14T11:30+05:30", to="st_backup", status="proposed")
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["followup"]["owner"], "st_owner")
        self.assertIsNone(res["followup"]["handoff"])

    def test_accepted_handoff_and_historical_ownership(self) -> None:
        tables = helpers.make_base_tables()
        # Accepted handoff at 12:00: st_owner -> st_backup
        tables["handoffs"].append(
            helpers.make_handoff("ho_acc", at="2026-12-14T12:00+05:30", to="st_backup", status="accepted")
        )
        # Mail from st_backup BEFORE handoff (11:50) does NOT count; mail from st_owner AFTER handoff (12:10) does NOT count
        tables["mail"].extend(
            [
                helpers.make_mail(
                    "m_early_backup",
                    at="2026-12-14T11:50+05:30",
                    sender="backup@acme.example",
                    to="desk@vendor.example",
                    body="HOLD LOT-12 / 12 buses",
                    delivery="delivered",
                ),
                helpers.make_mail(
                    "m_late_old_owner",
                    at="2026-12-14T12:10+05:30",
                    sender="owner@acme.example",
                    to="desk@vendor.example",
                    body="HOLD LOT-12 / 12 buses",
                    delivery="delivered",
                ),
            ]
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["followup"]["owner"], "st_backup")
        self.assertEqual(res["followup"]["handoff"], "ho_acc")
        self.assertIsNone(res["followup"]["receipt"])

        # Mail from st_owner BEFORE handoff (11:55) DOES count (historical then_owner)!
        tables["mail"].append(
            helpers.make_mail(
                "m_valid_old_owner",
                at="2026-12-14T11:55+05:30",
                sender="owner@acme.example",
                to="desk@vendor.example",
                body="HOLD LOT-12 / 12 buses",
                delivery="delivered",
            )
        )
        res2 = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res2["followup"]["receipt"], "m_valid_old_owner")
        self.assertEqual(res2["followup"]["owner"], "st_backup")
        self.assertEqual(res2["followup"]["handoff"], "ho_acc")
        self.assertEqual(res2["followup"]["state"], "kept")

    def test_retroactive_handoff_and_same_timestamp_handoff_mail_boundary(self) -> None:
        tables = helpers.make_base_tables()
        # Existing handoff at 12:30 -> st_vp, mail from st_backup at 12:00
        tables["handoffs"].append(
            helpers.make_handoff("ho_later", at="2026-12-14T12:30+05:30", to="st_vp", status="accepted")
        )
        tables["mail"].append(
            helpers.make_mail(
                "m_at_1200",
                at="2026-12-14T12:00+05:30",
                sender="backup@acme.example",
                to="desk@vendor.example",
                body="HOLD LOT-12 / shift",
                delivery="delivered",
            )
        )
        # Retroactively insert handoff at exact same timestamp 12:00 -> st_backup
        tables["handoffs"].append(
            helpers.make_handoff("ho_exact", at="2026-12-14T12:00+05:30", to="st_backup", status="accepted")
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["followup"]["receipt"], "m_at_1200")
        self.assertEqual(res["followup"]["owner"], "st_vp")

    def test_lead_sender_counts_and_invalid_mails_ignored(self) -> None:
        tables = helpers.make_base_tables()
        tables["staff"].append(helpers.make_staff("st_other", email="other@acme.example", role="analyst"))
        tables["mail"].extend(
            [
                helpers.make_mail(
                    "m_unauth",
                    at="2026-12-14T12:00+05:30",
                    sender="other@acme.example",
                    to="desk@vendor.example",
                    body="HOLD LOT-12 / ok",
                    delivery="delivered",
                ),
                helpers.make_mail(
                    "m_wrong_desk",
                    at="2026-12-14T12:05+05:30",
                    sender="lead@acme.example",
                    to="other@vendor.example",
                    body="HOLD LOT-12 / ok",
                    delivery="delivered",
                ),
                helpers.make_mail(
                    "m_wrong_lot",
                    at="2026-12-14T12:10+05:30",
                    sender="lead@acme.example",
                    to="desk@vendor.example",
                    body="HOLD LOT-12-B / ok",
                    delivery="delivered",
                ),
                helpers.make_mail(
                    "m_bounced",
                    at="2026-12-14T12:15+05:30",
                    sender="lead@acme.example",
                    to="desk@vendor.example",
                    body="HOLD LOT-12 / ok",
                    delivery="bounced",
                ),
                helpers.make_mail(
                    "m_draft",
                    at="2026-12-14T12:20+05:30",
                    sender="lead@acme.example",
                    to="desk@vendor.example",
                    body="HOLD LOT-12 / ok",
                    delivery="draft",
                ),
                helpers.make_mail(
                    "m_lead_valid_1",
                    at="2026-12-14T12:30+05:30",
                    sender="lead@acme.example",
                    to="DESK@VENDOR.EXAMPLE",
                    body="HOLD LOT-12 / ok",
                    delivery="delivered",
                ),
                helpers.make_mail(
                    "m_lead_valid_2",
                    at="2026-12-14T12:40+05:30",
                    sender="owner@acme.example",
                    to="desk@vendor.example",
                    body="HOLD LOT-12 / ok",
                    delivery="delivered",
                ),
            ]
        )
        res = helpers.eval_both(tables, helpers.make_question())
        # Earliest qualifying delivery wins
        self.assertEqual(res["followup"]["receipt"], "m_lead_valid_1")

    def test_task_at_due_and_cutoff_exact_boundaries(self) -> None:
        # 1. Before task.at is ignored; at task.at counts
        tables = helpers.make_base_tables()
        tables["mail"].append(
            helpers.make_mail(
                "m_before_task",
                at="2026-12-14T08:59:59+05:30",
                sender="owner@acme.example",
                to="desk@vendor.example",
                body="HOLD LOT-12 / too early",
                delivery="delivered",
            )
        )
        res_open = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T15:30+05:30"))
        self.assertIsNone(res_open["followup"]["receipt"])
        self.assertEqual(res_open["followup"]["state"], "open")

        res_overdue = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T15:30:01+05:30"))
        self.assertEqual(res_overdue["followup"]["state"], "overdue")

        res_expired = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T17:00+05:30"))
        self.assertEqual(res_expired["followup"]["state"], "expired")

        # Delivery at exact cutoff is excluded (>= cutoff)
        tables["mail"].append(
            helpers.make_mail(
                "m_at_cutoff",
                at="2026-12-14T17:00+05:30",
                sender="owner@acme.example",
                to="desk@vendor.example",
                body="HOLD LOT-12 / too late",
                delivery="delivered",
            )
        )
        res_still_expired = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T17:05+05:30"))
        self.assertIsNone(res_still_expired["followup"]["receipt"])
        self.assertEqual(res_still_expired["followup"]["state"], "expired")

        # Delivery at due + 1s (and < cutoff) -> late
        tables["mail"].append(
            helpers.make_mail(
                "m_late",
                at="2026-12-14T15:30:01+05:30",
                sender="owner@acme.example",
                to="desk@vendor.example",
                body="HOLD LOT-12 / late",
                delivery="delivered",
            )
        )
        res_late = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T17:05+05:30"))
        self.assertEqual(res_late["followup"]["receipt"], "m_late")
        self.assertEqual(res_late["followup"]["state"], "late")


if __name__ == "__main__":
    unittest.main()

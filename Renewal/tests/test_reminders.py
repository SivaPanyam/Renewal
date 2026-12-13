"""Tests for next action precedence and reminder state machine."""
from __future__ import annotations

import unittest

try:
    from . import helpers
except ImportError:
    import helpers


class TestReminders(unittest.TestCase):
    def test_action_precedence_order(self) -> None:
        # 1. closed beats expired, paused, and cleared
        tables = helpers.make_base_tables(include_signoffs=True)
        tables["chat"].append(
            helpers.make_chat("ch_pause", at="2026-12-14T12:00+05:30", writer="st_vp", text="Pause supplier contact")
        )
        tables["mail"].append(
            helpers.make_mail(
                "m_hold",
                at="2026-12-14T12:30+05:30",
                sender="owner@acme.example",
                to="desk@vendor.example",
                body="HOLD LOT-12 / done",
                delivery="delivered",
            )
        )
        res_closed = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T17:05+05:30"))
        self.assertEqual(res_closed["next"]["action"], "closed")
        self.assertEqual(res_closed["next"]["reminder"], "cancel")
        self.assertIsNone(res_closed["next"]["ring"])

        # 2. escalate (expired, no receipt) beats pause_contact and review_price
        tables["mail"] = [m for m in tables["mail"] if m["id"] != "m_hold"]
        res_esc = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T17:00+05:30"))
        self.assertEqual(res_esc["next"]["action"], "escalate")
        self.assertEqual(res_esc["next"]["reminder"], "cancel")

        # 3. pause_contact beats review_price (cleared=True)
        res_pause = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T14:00+05:30"))
        self.assertEqual(res_pause["next"]["action"], "pause_contact")

        # 4. review_price when cleared and not paused
        tables["chat"] = []
        res_review = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T14:00+05:30"))
        self.assertEqual(res_review["next"]["action"], "review_price")

        # 5. request_hold when not cleared
        tables["signoffs"] = []
        res_hold = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T14:00+05:30"))
        self.assertEqual(res_hold["next"]["action"], "request_hold")

    def test_all_five_reminder_states_and_past_ring_preservation(self) -> None:
        # create (no ledger)
        tables = helpers.make_base_tables(include_reminder=False)
        res_create = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T16:00+05:30"))
        self.assertEqual(res_create["next"]["reminder"], "create")
        # due - 15m preserved even when q_at (16:00) > 15:15
        self.assertEqual(res_create["next"]["ring"], "2026-12-14T15:15+05:30")
        self.assertIsNone(res_create["next"]["ledger"])

        # keep (open ledger matches owner and due - 15m)
        tables["reminders"].append(helpers.make_reminder("rem1", owner="st_owner", due="2026-12-14T15:15+05:30", status="open"))
        res_keep = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T16:00+05:30"))
        self.assertEqual(res_keep["next"]["reminder"], "keep")
        self.assertEqual(res_keep["next"]["ledger"], "rem1")

        # replace (ownership changed via accepted handoff)
        tables["handoffs"].append(helpers.make_handoff("ho1", at="2026-12-14T12:00+05:30", to="st_backup", status="accepted"))
        res_replace_owner = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T16:00+05:30"))
        self.assertEqual(res_replace_owner["next"]["reminder"], "replace")
        self.assertEqual(res_replace_owner["next"]["ledger"], "rem1")

        # cancel (open ledger + expired)
        res_cancel = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T17:00+05:30"))
        self.assertEqual(res_cancel["next"]["reminder"], "cancel")
        self.assertIsNone(res_cancel["next"]["ring"])
        self.assertEqual(res_cancel["next"]["ledger"], "rem1")

        # none (closed ledger + expired)
        tables["reminders"].append(
            helpers.make_reminder("rem2_closed", at="2026-12-14T17:00+05:30", owner="st_backup", status="closed")
        )
        res_none = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T17:05+05:30"))
        self.assertEqual(res_none["next"]["reminder"], "none")
        self.assertIsNone(res_none["next"]["ring"])
        self.assertEqual(res_none["next"]["ledger"], "rem2_closed")

    def test_closed_ledger_on_active_task_triggers_create(self) -> None:
        tables = helpers.make_base_tables(include_reminder=False)
        tables["reminders"].append(
            helpers.make_reminder("rem_closed", at="2026-12-14T10:00+05:30", status="closed")
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["next"]["reminder"], "create")
        self.assertEqual(res["next"]["ledger"], "rem_closed")


if __name__ == "__main__":
    unittest.main()

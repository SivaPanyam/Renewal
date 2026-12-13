"""Tests for access control, cross-org ID/room collision isolation, and privacy redaction."""
from __future__ import annotations

import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


class TestAccessControl(unittest.TestCase):
    def test_missing_grant_and_unknown_viewer_return_all_null(self) -> None:
        tables = helpers.make_base_tables()
        tables["access"] = []
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res, {g: None for g in solve.GROUPS})

        tables2 = helpers.make_base_tables()
        res_unknown = helpers.eval_both(tables2, helpers.make_question(viewer="unknown_user"))
        self.assertEqual(res_unknown, {g: None for g in solve.GROUPS})

    def test_revoked_access_and_exact_grant_revoke_timestamps(self) -> None:
        tables = helpers.make_base_tables()
        tables["access"].append(
            helpers.make_access("acc_rev", at="2026-12-14T13:00+05:30", viewer="st_lead", state="revoke")
        )
        # Before grant (07:59) -> denied
        self.assertEqual(
            helpers.eval_both(tables, helpers.make_question(at="2026-12-14T07:59+05:30")),
            {g: None for g in solve.GROUPS},
        )
        # At exact grant (08:00) -> granted (task exists at 09:00, test at 09:00 with grant at 09:00)
        tables_exact = helpers.make_base_tables()
        tables_exact["access"] = [
            helpers.make_access("acc_g", at="2026-12-14T09:00+05:30", viewer="st_lead", state="grant")
        ]
        res_granted = helpers.eval_both(tables_exact, helpers.make_question(at="2026-12-14T09:00+05:30"))
        self.assertIsNotNone(res_granted["agreement"])

        # At exact revoke (13:00) -> revoked (exclusive revocation)
        res_revoked = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T13:00+05:30"))
        self.assertEqual(res_revoked, {g: None for g in solve.GROUPS})

        # Re-granted at 13:30 -> restored
        tables["access"].append(
            helpers.make_access("acc_regrant", at="2026-12-14T13:30+05:30", viewer="st_lead", state="grant")
        )
        res_restored = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T13:30+05:30"))
        self.assertIsNotNone(res_restored["agreement"])

    def test_cross_org_room_and_id_collision_isolation(self) -> None:
        acme = helpers.make_base_tables(org="ACME", room="R1")
        zz = helpers.make_base_tables(org="ZZ", room="R1")
        # Customize ZZ records while keeping identical IDs and room="R1"
        zz["tasks"][0]["due"] = "2026-12-14T16:00+05:30"
        for d in zz["documents"]:
            if d["id"] == "doc_ag1":
                d["text"] = helpers.make_agreement_text(
                    lot="LOT-ZZ",
                    fleet_line="Fleet | INR 24,00,000 | year",
                    supplier="zz_supplier@zz.example",
                    desk="zz_desk@zz.example",
                    cutoff="2026-12-14T18:00+05:30",
                )
            elif d["id"] == "doc_am1":
                d["text"] = helpers.make_amendment_text(
                    series="A",
                    standby_line="Standby vehicles | INR 20,000 | month",
                )
            elif d["id"] == "doc_q1":
                d["lot"] = "LOT-ZZ"
                d["text"] = helpers.make_quote_text(
                    lot="LOT-ZZ",
                    fleet_line="Fleet | INR 28,00,000 | year",
                    dispatch_line=None,
                    mobilisation_line="Mobilisation | INR 1,00,000 | once",
                )
        for m in zz["mail"]:
            if m["id"] == "m_q1":
                m["sender"] = "zz_supplier@zz.example"

        q_acme = helpers.make_question("q_acme", org="ACME", viewer="st_lead", task="t1")
        q_zz = helpers.make_question("q_zz", org="ZZ", viewer="st_lead", task="t1")

        expected_acme = helpers.eval_both(acme, q_acme)
        expected_zz = helpers.eval_both(zz, q_zz)
        self.assertNotEqual(expected_acme["agreement"]["lot"], expected_zz["agreement"]["lot"])

        combined = {t: acme[t] + zz[t] for t in solve.TABLES}
        ctx = solve.prepare(combined)
        self.assertEqual(solve.answer(q_acme, ctx), expected_acme)
        self.assertEqual(solve.answer(q_zz, ctx), expected_zz)

    def test_cross_room_isolation_within_same_org(self) -> None:
        tables = helpers.make_base_tables(org="ACME", room="R1")
        # Grant in R2 does NOT grant access to task in R1
        tables["access"] = [helpers.make_access("acc_r2", org="ACME", room="R2", viewer="st_lead", state="grant")]
        self.assertEqual(helpers.eval_both(tables, helpers.make_question()), {g: None for g in solve.GROUPS})

        # Grant in R1, plus decoy higher-revision quote and pause chat in R2
        tables["access"].append(helpers.make_access("acc_r1", org="ACME", room="R1", viewer="st_lead", state="grant"))
        tables["documents"].append(
            helpers.make_doc(
                "doc_q_r2",
                org="ACME",
                room="R2",
                at="2026-12-14T12:00+05:30",
                kind="quotation",
                parent="doc_ag1",
                status="issued",
                effective="2026-12-14T12:00+05:30",
                revision=99,
                lot="LOT-12",
            )
        )
        tables["chat"].append(
            helpers.make_chat("ch_r2", org="ACME", room="R2", writer="st_vp", text="Pause supplier contact", link="t1")
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["price"]["quote"], "doc_q1")
        self.assertFalse(res["approval"]["paused"])

    def test_unauthorized_explain_reveals_zero_task_details(self) -> None:
        tables = helpers.make_base_tables()
        tables["access"].append(
            helpers.make_access("acc_rev", at="2026-12-14T13:00+05:30", viewer="st_lead", state="revoke")
        )
        ctx = solve.prepare(tables)
        explanation = solve.explain_question(helpers.make_question(at="2026-12-14T14:00+05:30"), ctx)
        self.assertIn("Access denied", explanation)
        for secret in ("doc_ag1", "LOT-12", "desk@vendor.example", "doc_q1", "st_owner", "1,320,000", "1,344,000"):
            self.assertNotIn(secret, explanation)


if __name__ == "__main__":
    unittest.main()

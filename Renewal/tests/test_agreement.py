"""Tests for agreement selection, docket fallback, amendments, and tie-breaking."""
from __future__ import annotations

import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


class TestAgreement(unittest.TestCase):
    def test_signed_agreement_and_signed_amendment(self) -> None:
        tables = helpers.make_base_tables()
        res = helpers.eval_both(tables, helpers.make_question())
        ag = res["agreement"]
        self.assertEqual(ag["source"], "doc_ag1")
        self.assertEqual(ag["riders"], ["doc_am1"])
        self.assertEqual(ag["lot"], "LOT-12")
        self.assertEqual(ag["desk"], "desk@vendor.example")
        self.assertEqual(ag["cutoff"], "2026-12-14T17:00+05:30")
        self.assertEqual(ag["original"], 1200000)
        self.assertEqual(ag["current"], 1320000)

    def test_draft_task_source_resolves_to_signed_agreement_same_docket(self) -> None:
        tables = helpers.make_base_tables(include_amendment=False, include_quote=False)
        tables["documents"].append(
            helpers.make_doc(
                "doc_ag_draft",
                at="2026-12-13T10:00+05:30",
                kind="agreement",
                docket="dk1",
                status="draft",
                effective="2026-12-13T10:00+05:30",
                text=helpers.make_agreement_text(lot="WRONG-LOT"),
            )
        )
        tables["tasks"][0]["source"] = "doc_ag_draft"
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["agreement"]["source"], "doc_ag1")
        self.assertEqual(res["agreement"]["lot"], "LOT-12")

    def test_draft_task_source_with_no_signed_docket_match_returns_null(self) -> None:
        tables = helpers.make_base_tables(include_amendment=False, include_quote=False)
        tables["documents"] = [
            helpers.make_doc(
                "doc_ag_draft",
                at="2026-12-13T10:00+05:30",
                kind="agreement",
                docket="dk_only_draft",
                status="draft",
                effective="2026-12-13T10:00+05:30",
            )
        ]
        tables["tasks"][0]["source"] = "doc_ag_draft"
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res, {g: None for g in solve.GROUPS})

    def test_superseded_amendments_per_series_and_multiple_series(self) -> None:
        tables = helpers.make_base_tables(include_quote=False)
        tables["documents"].extend(
            [
                # Newer signed copy in series A supersedes doc_am1
                helpers.make_doc(
                    "doc_am1_v2",
                    at="2026-12-12T10:00+05:30",
                    kind="amendment",
                    parent="doc_ag1",
                    status="signed",
                    effective="2026-12-12T12:00+05:30",
                    series="A",
                    text=helpers.make_amendment_text(series="A", standby_line="Standby vehicles | INR 15,000 | month"),
                ),
                # Draft in series A must be ignored
                helpers.make_doc(
                    "doc_am1_draft",
                    at="2026-12-13T10:00+05:30",
                    kind="amendment",
                    parent="doc_ag1",
                    status="draft",
                    effective="2026-12-13T10:00+05:30",
                    series="A",
                    text=helpers.make_amendment_text(series="A", standby_line="Standby vehicles | INR 99,000 | month"),
                ),
                # Future-effective signed copy in series A must be ignored and not supersede doc_am1_v2
                helpers.make_doc(
                    "doc_am1_future_eff",
                    at="2026-12-13T15:00+05:30",
                    kind="amendment",
                    parent="doc_ag1",
                    status="signed",
                    effective="2027-01-01T00:00+05:30",
                    series="A",
                    text=helpers.make_amendment_text(series="A", standby_line="Standby vehicles | INR 88,000 | month"),
                ),
                # Separate series B with yearly service credit
                helpers.make_doc(
                    "doc_am2",
                    at="2026-12-12T14:00+05:30",
                    kind="amendment",
                    parent="doc_ag1",
                    status="signed",
                    effective="2026-12-12T14:00+05:30",
                    series="B",
                    text=helpers.make_amendment_text(
                        series="B",
                        standby_line=None,
                        credit_line="Service credit | INR 60,000 | year",
                    ),
                ),
            ]
        )
        res = helpers.eval_both(tables, helpers.make_question())
        ag = res["agreement"]
        self.assertEqual(set(ag["riders"]), {"doc_am1_v2", "doc_am2"})
        # 1,200,000 + (15,000 * 12) - 60,000 = 1,320,000
        self.assertEqual(ag["current"], 1320000)

    def test_standby_and_service_credit_monthly_annualization(self) -> None:
        tables = helpers.make_base_tables(include_amendment=False, include_quote=False)
        tables["documents"].append(
            helpers.make_doc(
                "doc_am_both",
                at="2026-12-11T10:00+05:30",
                kind="amendment",
                parent="doc_ag1",
                status="signed",
                effective="2026-12-11T10:00+05:30",
                series="C",
                text=helpers.make_amendment_text(
                    series="C",
                    standby_line="Standby vehicles | INR 25,000 | month",
                    credit_line="Service credit | INR 5,000 | month",
                ),
            )
        )
        res = helpers.eval_both(tables, helpers.make_question())
        # 1,200,000 + 300,000 - 60,000 = 1,440,000
        self.assertEqual(res["agreement"]["current"], 1440000)

    def test_same_timestamp_tie_breaking_uses_max_id(self) -> None:
        tables = helpers.make_base_tables(include_amendment=False, include_quote=False)
        tables["documents"].extend(
            [
                helpers.make_doc(
                    "doc_am_a",
                    at="2026-12-12T10:00+05:30",
                    kind="amendment",
                    parent="doc_ag1",
                    status="signed",
                    effective="2026-12-12T10:00+05:30",
                    series="S",
                    text=helpers.make_amendment_text(series="S", standby_line="Standby vehicles | INR 1,000 | month"),
                ),
                helpers.make_doc(
                    "doc_am_z",
                    at="2026-12-12T10:00+05:30",
                    kind="amendment",
                    parent="doc_ag1",
                    status="signed",
                    effective="2026-12-12T10:00+05:30",
                    series="S",
                    text=helpers.make_amendment_text(series="S", standby_line="Standby vehicles | INR 2,000 | month"),
                ),
            ]
        )
        res = helpers.eval_both(tables, helpers.make_question())
        self.assertEqual(res["agreement"]["riders"], ["doc_am_z"])
        self.assertEqual(res["agreement"]["current"], 1224000)


if __name__ == "__main__":
    unittest.main()

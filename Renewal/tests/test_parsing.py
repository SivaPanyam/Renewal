"""Tests for timestamp parsing, IST formatting, money lines, and agreement field extraction."""
from __future__ import annotations

import unittest

try:
    from . import helpers
except ImportError:
    import helpers  # noqa: F401
import solve


class TestParsing(unittest.TestCase):
    def test_timestamp_equivalent_offsets(self) -> None:
        ist = solve.parse_ts_sec("2026-12-14T16:00+05:30")
        utc_plus = solve.parse_ts_sec("2026-12-14T10:30+00:00")
        utc_z = solve.parse_ts_sec("2026-12-14T10:30:00Z")
        self.assertEqual(ist, utc_plus)
        self.assertEqual(ist, utc_z)

    def test_format_ist_from_utc(self) -> None:
        ts = solve.parse_ts_sec("2026-12-14T10:30Z")
        self.assertEqual(solve.format_ist(ts), "2026-12-14T16:00+05:30")

    def test_naive_iso_timestamp_rejected(self) -> None:
        with self.assertRaises(ValueError):
            solve.parse_ts_sec("2026-12-14T12:00")
        with self.assertRaises(ValueError):
            solve.parse_ts_sec("2026-12-14T12:00:00")

    def test_parse_indian_comma_money_lines(self) -> None:
        text = (
            "Fleet | INR 4,76,000 | month\n"
            "Dispatch | INR 1,20,000 | year\n"
            "Mobilisation | INR 1,80,000 | once\n"
            "Refundable deposit | INR 2,50,000 | once\n"
            "Optional GPS | INR 9,500 | month\n"
            "One-time fit-out | INR 45,000 | once\n"
            "Taxes | INR 10,000 | month\n"
        )
        parsed = solve.parse_money_lines(text)
        self.assertEqual(parsed["annual"]["fleet"], 476000 * 12)
        self.assertEqual(parsed["annual"]["dispatch"], 120000)
        self.assertEqual(parsed["once"]["mobilisation"], 180000)
        self.assertEqual(parsed["annual"]["optional gps"], 9500 * 12)
        self.assertEqual(parsed["once"]["one-time fit-out"], 45000)

    def test_parse_agreement_fields_typed_lot_and_text_fallback(self) -> None:
        text = (
            "Header\n"
            "Schedule PN-N12. Signed by both parties.\n"
            "Fleet | INR 4,00,000 | month\n"
            "One-time fit-out | INR 45,000 | once\n"
            "Refundable deposit | INR 1,25,000 | once\n"
            "Optional GPS | INR 9,500 | month\n"
            "Only offers from Kavya.Rao@Copperleaf.Example count.\n"
            "Write to Pune.Nights@Copperleaf.Example before 2026-12-14T11:30Z to reserve.\n"
        )
        doc = helpers.make_doc("ag1", text=text)
        fields = solve.parse_agreement_fields(doc)
        self.assertEqual(fields["lot"], "PN-N12")
        self.assertEqual(fields["supplier_sender"], "kavya.rao@copperleaf.example")
        self.assertEqual(fields["desk"], "pune.nights@copperleaf.example")
        self.assertEqual(fields["cutoff_sec"], solve.parse_ts_sec("2026-12-14T17:00+05:30"))
        self.assertEqual(fields["original"], 4800000)

        doc_typed = helpers.make_doc("ag2", text=text, lot="OVERRIDE-99")
        self.assertEqual(solve.parse_agreement_fields(doc_typed)["lot"], "OVERRIDE-99")


if __name__ == "__main__":
    unittest.main()

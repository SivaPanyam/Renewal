"""CLI integration tests for solve.py (--inspect, --explain, JSONL output shape)."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


class TestIntegrationCLI(unittest.TestCase):
    def _run_solve(self, *args: str) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(helpers.RENEWAL_DIR / "solve.py"), *args]
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    def test_inspect_flag(self) -> None:
        folder = str(helpers.RENEWAL_DIR / "data" / "1000" / "renewal")
        proc = self._run_solve(folder, "--inspect")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("questions 121", proc.stdout)
        self.assertIn("Output fields q agreement price approval followup next", proc.stdout)

    def test_explain_authorized_question_cites_settling_and_multi_category_rejected(self) -> None:
        folder = str(helpers.RENEWAL_DIR / "data" / "1000" / "renewal")
        proc = self._run_solve(folder, "--explain", "x29e267e6f08b")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout

        # Owner & settling record IDs
        for token in (
            "Arjun Mehta",
            "x3a55a8c76652",
            "xe0bab9171b00",
            "xf193cf1f065f",
            "xd45d4a1e193d",
            "x644f190f879f",
            "xd08f8b22adbc",
            "x89062471f7b3",
            "x31a1fa36f089",
            "xec21a9c1ba3a",
            "x414554e45b39",
        ):
            self.assertIn(token, out)

        # Must surface rejected evidence across categories (not crowded out by amendments)
        self.assertIn("Amendment ", out)
        self.assertIn("Quotation ", out)
        self.assertIn("Mail ", out)

    def test_explain_unauthorized_question_privacy_redaction(self) -> None:
        folder = str(helpers.RENEWAL_DIR / "data" / "1000" / "renewal")
        proc = self._run_solve(folder, "--explain", "x1c2d4486a21a")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("Access denied", out)
        for secret in (
            "xe0bab9171b00",
            "Arjun Mehta",
            "PN-N12",
            "pune.nights@copperleaf.example",
            "5,808,000",
            "xd45d4a1e193d",
        ):
            self.assertNotIn(secret, out)

    def test_stdout_jsonl_schema_no_unexpected_fields(self) -> None:
        folder = str(helpers.RENEWAL_DIR / "data" / "1000" / "renewal")
        proc = self._run_solve(folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 121)
        expected_keys = {"q", *solve.GROUPS}
        for line in lines:
            row = json.loads(line)
            self.assertEqual(set(row.keys()), expected_keys)


if __name__ == "__main__":
    unittest.main()

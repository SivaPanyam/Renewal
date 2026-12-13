"""Phase 11 business-rule matrix & official dataset invariance tests."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
from typing import Any
import unittest

try:
    from . import helpers
except ImportError:
    import helpers
import solve


def _convert_iso_ts(ts_str: str, mode: int) -> str:
    """Convert a timezone-aware ISO-8601 timestamp into +05:30, +00:00, or Z form."""
    normalized = ts_str[:-1] + "+00:00" if ts_str.endswith("Z") else ts_str
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        raise ValueError(f"Expected timezone-aware timestamp, got {ts_str!r}")
    variant = mode % 3
    if variant == 0:
        target = dt.astimezone(solve.IST)
        fmt = "%Y-%m-%dT%H:%M:%S+05:30" if target.second else "%Y-%m-%dT%H:%M+05:30"
        return target.strftime(fmt)
    target = dt.astimezone(timezone.utc)
    if variant == 1:
        fmt = "%Y-%m-%dT%H:%M:%S+00:00" if target.second else "%Y-%m-%dT%H:%M+00:00"
        return target.strftime(fmt)
    fmt = "%Y-%m-%dT%H:%M:%SZ" if target.second else "%Y-%m-%dT%H:%MZ"
    return target.strftime(fmt)


def _solve_all_by_qid(
    tables: dict[str, list[dict[str, Any]]],
    questions: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Run indexed solve.prepare + solve.answer and map {qid: answer_dict}."""
    ctx = solve.prepare(tables)
    return {q["id"]: solve.answer(q, ctx) for q in questions}


def _rewrite_timestamps(
    tables: dict[str, list[dict[str, Any]]],
    questions: list[dict[str, Any]],
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Deep-clone tables + questions and rotate every ISO timestamp across +05:30, +00:00, and Z."""
    out_tables = copy.deepcopy(tables)
    out_questions = copy.deepcopy(questions)
    counter = 0

    for table_name in solve.TABLES:
        for rec in out_tables[table_name]:
            for field_name in ("at", "due", "effective", "access_ends"):
                val = rec.get(field_name)
                if isinstance(val, str) and val:
                    rec[field_name] = _convert_iso_ts(val, counter)
                    counter += 1
            if table_name == "documents" and rec.get("kind") == "agreement" and isinstance(rec.get("text"), str):
                def _repl(match: Any) -> str:
                    nonlocal counter
                    prefix = match.group(0)[: -len(match.group(2))]
                    converted = _convert_iso_ts(match.group(2), counter)
                    counter += 1
                    return f"{prefix}{converted}"

                rec["text"] = solve._DESK_CUTOFF_RE.sub(_repl, rec["text"])

    for q in out_questions:
        q["at"] = _convert_iso_ts(q["at"], counter)
        counter += 1

    return out_tables, out_questions


def _build_poisoned_zz_clone(tables: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """Clone all TW records with org='ZZ_CLONE', identical room/id keys, and poisoned values."""
    combined = copy.deepcopy(tables)
    for table_name in solve.TABLES:
        clones: list[dict[str, Any]] = []
        for rec in tables[table_name]:
            if rec.get("org") != "TW":
                continue
            c = copy.deepcopy(rec)
            c["org"] = "ZZ_CLONE"
            if table_name == "access":
                c["state"] = "revoke"
            elif table_name == "documents":
                kind = c.get("kind")
                if kind == "agreement":
                    c["text"] = helpers.make_agreement_text(
                        lot=c.get("lot") or "LOT-POISON",
                        fleet_line="Fleet | INR 9,99,99,999 | year",
                    )
                elif kind == "amendment":
                    c["text"] = helpers.make_amendment_text(
                        series=c.get("series") or "A",
                        standby_line="Standby vehicles | INR 9,99,999 | month",
                    )
                elif kind == "quotation":
                    c["revision"] = 999
                    c["text"] = helpers.make_quote_text(
                        lot=c.get("lot") or "LOT-POISON",
                        fleet_line="Fleet | INR 9,99,99,999 | year",
                        dispatch_line="Dispatch | INR 9,99,999 | month",
                        mobilisation_line="Mobilisation | INR 9,99,999 | once",
                    )
            elif table_name == "mail":
                if c.get("delivery") == "delivered":
                    c["body"] = "HOLD POISON / fake receipt"
            elif table_name == "chat":
                c["text"] = "Pause supplier contact (poisoned clone)"
            elif table_name == "policy":
                c["max_bps"] = 0
                c["year_one_limit"] = 0
            elif table_name == "signoffs":
                c["decision"] = "rejected"
            elif table_name == "handoffs":
                c["status"] = "accepted"
                c["to"] = "zz_clone_poison_owner"
            elif table_name == "reminders":
                c["status"] = "closed"
            elif table_name == "tasks":
                c["owner"] = "zz_clone_poison_owner"
            clones.append(c)
        combined[table_name].extend(clones)
    return combined


class TestOfficialDatasetInvariance(unittest.TestCase):
    """Verify full-dataset invariance across 1000 and 10000 official Renewal datasets."""

    datasets: dict[str, tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, dict[str, Any]]]] = {}

    @classmethod
    def setUpClass(cls) -> None:
        for name in ("1000", "10000"):
            folder = helpers.RENEWAL_DIR / "data" / name / "renewal"
            tables = solve.load_tables(folder)
            questions = solve.load_questions(folder)
            baseline = _solve_all_by_qid(tables, questions)
            cls.datasets[name] = (tables, questions, baseline)

    def test_shuffled_records_and_questions_invariance(self) -> None:
        for name in ("1000", "10000"):
            tables, questions, baseline = self.datasets[name]
            with self.subTest(dataset=name):
                rng = random.Random(42)
                shuffled_tables = {t: list(tables[t]) for t in solve.TABLES}
                for t in solve.TABLES:
                    rng.shuffle(shuffled_tables[t])
                shuffled_questions = list(questions)
                rng.shuffle(shuffled_questions)

                actual = _solve_all_by_qid(shuffled_tables, shuffled_questions)
                self.assertEqual(actual, baseline)

    def test_identical_duplicates_every_5th_record_invariance(self) -> None:
        for name in ("1000", "10000"):
            tables, questions, baseline = self.datasets[name]
            with self.subTest(dataset=name):
                dup_tables: dict[str, list[dict[str, Any]]] = {}
                for t in solve.TABLES:
                    rows: list[dict[str, Any]] = []
                    for idx, rec in enumerate(tables[t]):
                        rows.append(rec)
                        if idx % 5 == 0:
                            rows.append(copy.deepcopy(rec))
                    dup_tables[t] = rows

                actual = _solve_all_by_qid(dup_tables, questions)
                self.assertEqual(actual, baseline)

    def test_equivalent_timezone_representations_invariance(self) -> None:
        for name in ("1000", "10000"):
            tables, questions, baseline = self.datasets[name]
            with self.subTest(dataset=name):
                tz_tables, tz_questions = _rewrite_timestamps(tables, questions)

                # Confirm all three ISO representations (+05:30, +00:00, Z) were exercised
                q_ats = [q["at"] for q in tz_questions]
                self.assertTrue(any(ts.endswith("+05:30") for ts in q_ats))
                self.assertTrue(any(ts.endswith("+00:00") for ts in q_ats))
                self.assertTrue(any(ts.endswith("Z") for ts in q_ats))

                actual = _solve_all_by_qid(tz_tables, tz_questions)
                self.assertEqual(actual, baseline)

    def test_cross_org_zz_clone_collision_invariance(self) -> None:
        for name in ("1000", "10000"):
            tables, questions, baseline = self.datasets[name]
            with self.subTest(dataset=name):
                combined = _build_poisoned_zz_clone(tables)
                tw_questions = [q for q in questions if q.get("org") == "TW"]
                self.assertGreater(len(tw_questions), 0)

                ctx = solve.prepare(combined)
                for q in tw_questions:
                    self.assertEqual(solve.answer(q, ctx), baseline[q["id"]])

    def test_fresh_folder_without_checks_jsonl_matches_reference_outputs(self) -> None:
        cases = (
            ("1000", helpers.RENEWAL_DIR / "pilot.jsonl"),
            ("10000", helpers.RENEWAL_DIR / "rollout.jsonl"),
        )
        for name, ref_path in cases:
            src_dir = helpers.RENEWAL_DIR / "data" / name / "renewal"
            with self.subTest(dataset=name), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                in_dir = tmp_path / "renewal"
                in_dir.mkdir()
                for item in src_dir.iterdir():
                    if item.is_file() and item.name != "checks.jsonl":
                        shutil.copy2(item, in_dir / item.name)
                self.assertFalse((in_dir / "checks.jsonl").exists())

                out_path = tmp_path / "out.jsonl"
                proc = subprocess.run(
                    [sys.executable, str(helpers.RENEWAL_DIR / "solve.py"), str(in_dir), "-o", str(out_path)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(out_path.read_bytes(), ref_path.read_bytes())


class TestBusinessRuleEdges(unittest.TestCase):
    """Explicit business-rule edge case checks across indexed and naive solvers."""

    def test_exact_time_revocation_returns_all_null(self) -> None:
        tables = helpers.make_base_tables()
        tables["access"].append(
            helpers.make_access("acc_rev", at="2026-12-14T13:00+05:30", viewer="st_lead", state="revoke")
        )
        expected_null = {g: None for g in solve.GROUPS}

        # 1 second before revoke_at -> granted
        res_before = helpers.eval_both(tables, helpers.make_question(at="2026-12-14T12:59:59+05:30"))
        self.assertIsNotNone(res_before["agreement"])

        # Exact revoke_at (in IST and equivalent UTC Z) -> all-null
        self.assertEqual(
            helpers.eval_both(tables, helpers.make_question(at="2026-12-14T13:00+05:30")),
            expected_null,
        )
        self.assertEqual(
            helpers.eval_both(tables, helpers.make_question(at="2026-12-14T07:30:00Z")),
            expected_null,
        )

    def test_same_timestamp_signoffs_and_reminders_tie_break_by_id_order_independent(self) -> None:
        ts_so = "2026-12-14T11:00+05:30"
        ts_rem = "2026-12-14T10:00+05:30"

        so_vp_low = helpers.make_signoff("so_vp_a", at=ts_so, by="st_vp", decision="approved")
        so_vp_high = helpers.make_signoff("so_vp_z", at=ts_so, by="st_vp", decision="hold")
        so_fin_low = helpers.make_signoff("so_fin_a", at=ts_so, by="st_fin", decision="hold")
        so_fin_high = helpers.make_signoff("so_fin_z", at=ts_so, by="st_fin", decision="cleared")

        rem_low = helpers.make_reminder("rem_a", at=ts_rem, owner="st_owner", due="2026-12-14T15:15+05:30", status="open")
        rem_high = helpers.make_reminder("rem_z", at=ts_rem, owner="st_owner", due="2026-12-14T15:15+05:30", status="closed")

        results = []
        for signoff_order in ([so_vp_low, so_vp_high, so_fin_low, so_fin_high], [so_fin_high, so_vp_high, so_fin_low, so_vp_low]):
            for rem_order in ([rem_low, rem_high], [rem_high, rem_low]):
                tables = helpers.make_base_tables(include_signoffs=False, include_reminder=False)
                tables["signoffs"] = copy.deepcopy(signoff_order)
                tables["reminders"] = copy.deepcopy(rem_order)
                res = helpers.eval_both(tables, helpers.make_question())
                results.append(res)

        for res in results:
            self.assertEqual(res, results[0])
        self.assertEqual(results[0]["approval"]["vp"], "so_vp_z")
        self.assertEqual(results[0]["approval"]["finance"], "so_fin_z")
        self.assertFalse(results[0]["approval"]["cleared"])
        self.assertEqual(results[0]["next"]["ledger"], "rem_z")
        self.assertEqual(results[0]["next"]["reminder"], "create")

    def test_mandatory_dispatch_included_and_optional_gps_excluded(self) -> None:
        tables_base = helpers.make_base_tables(include_amendment=False)
        for d in tables_base["documents"]:
            if d["id"] == "doc_q1":
                d["text"] = helpers.make_quote_text(
                    fleet_line="Fleet | INR 12,00,000 | year",
                    dispatch_line="Dispatch | INR 12,000 | month",
                    mobilisation_line="Mobilisation | INR 50,000 | once",
                )
        res_base = helpers.eval_both(tables_base, helpers.make_question())
        # 1,200,000 + 12 * 12,000 = 1,344,000; Optional GPS (9,500/mo) excluded
        self.assertEqual(res_base["price"]["annual"], 1344000)
        self.assertEqual(res_base["price"]["year_one"], 1394000)

        # Inflate Optional GPS drastically -> price must stay identical
        tables_gps = copy.deepcopy(tables_base)
        for d in tables_gps["documents"]:
            if d["id"] == "doc_q1":
                d["text"] = d["text"].replace("Optional GPS | INR 9,500 | month", "Optional GPS | INR 9,99,000 | month")
        res_gps = helpers.eval_both(tables_gps, helpers.make_question())
        self.assertEqual(res_gps["price"], res_base["price"])

        # Remove Dispatch -> annual drops by 144,000
        tables_no_dispatch = helpers.make_base_tables(include_amendment=False)
        for d in tables_no_dispatch["documents"]:
            if d["id"] == "doc_q1":
                d["text"] = helpers.make_quote_text(
                    fleet_line="Fleet | INR 12,00,000 | year",
                    dispatch_line=None,
                    mobilisation_line="Mobilisation | INR 50,000 | once",
                )
        res_no_dispatch = helpers.eval_both(tables_no_dispatch, helpers.make_question())
        self.assertEqual(res_no_dispatch["price"]["annual"], 1200000)

    def test_non_qualifying_approval_ids_preserved_while_cleared_false(self) -> None:
        # 1. hold and withdrawn decisions still populate approval.vp and approval.finance
        tables_hw = helpers.make_base_tables(include_signoffs=False)
        tables_hw["signoffs"] = [
            helpers.make_signoff("so_vp_hold", by="st_vp", decision="hold"),
            helpers.make_signoff("so_fin_wd", by="st_fin", decision="withdrawn"),
        ]
        res_hw = helpers.eval_both(tables_hw, helpers.make_question())
        self.assertEqual(res_hw["approval"]["vp"], "so_vp_hold")
        self.assertEqual(res_hw["approval"]["finance"], "so_fin_wd")
        self.assertFalse(res_hw["approval"]["cleared"])

        # 2. over_limit=True with VP "approved" (needs "exception") and Finance "cleared"
        tables_ol = helpers.make_base_tables(include_amendment=False, include_signoffs=False)
        for d in tables_ol["documents"]:
            if d["id"] == "doc_q1":
                d["text"] = helpers.make_quote_text(
                    fleet_line="Fleet | INR 14,00,000 | year",
                    dispatch_line=None,
                    mobilisation_line=None,
                )
        tables_ol["signoffs"] = [
            helpers.make_signoff("so_vp_app", by="st_vp", decision="approved"),
            helpers.make_signoff("so_fin_clr", by="st_fin", decision="cleared"),
        ]
        res_ol = helpers.eval_both(tables_ol, helpers.make_question())
        self.assertTrue(res_ol["approval"]["over_limit"])
        self.assertEqual(res_ol["approval"]["vp"], "so_vp_app")
        self.assertEqual(res_ol["approval"]["finance"], "so_fin_clr")
        self.assertFalse(res_ol["approval"]["cleared"])


if __name__ == "__main__":
    unittest.main()

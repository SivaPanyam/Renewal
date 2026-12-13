"""Tests for Phase 10 input resilience: UTF-8 BOM handling, tolerant quarantine, fail-closed authority, and CLI isolation."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any

try:
    from . import helpers
except ImportError:
    import helpers
import solve


def _write_dataset(
    folder: Path,
    tables: dict[str, list[dict[str, Any]]],
    questions: list[dict[str, Any]],
    *,
    bom_files: set[str] | None = None,
) -> None:
    bom_files = bom_files or set()
    for name in solve.TABLES:
        path = folder / f"{name}.jsonl"
        payload = "\n".join(json.dumps(r) for r in tables.get(name, ()))
        if payload:
            payload += "\n"
        raw = payload.encode("utf-8")
        if name in bom_files:
            raw = b"\xef\xbb\xbf" + raw
        path.write_bytes(raw)

    q_payload = "\n".join(json.dumps(q) for q in questions)
    if q_payload:
        q_payload += "\n"
    q_raw = q_payload.encode("utf-8")
    if "questions" in bom_files:
        q_raw = b"\xef\xbb\xbf" + q_raw
    (folder / "questions.jsonl").write_bytes(q_raw)


def _merge_tables(*table_sets: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    merged: dict[str, list[dict[str, Any]]] = {t: [] for t in solve.TABLES}
    for ts in table_sets:
        for t in solve.TABLES:
            merged[t].extend(ts.get(t, ()))
    return merged


def _make_scoped_fixture() -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Build multi-org, multi-room, multi-task dataset:
    - ACME/R1: t1, t1_sib
    - ACME/R2: t2
    - BETA/R1: t3
    """
    acme_r1 = helpers.make_base_tables(
        org="ACME",
        room="R1",
        include_handoff=True,
        include_chat=True,
    )
    # Add sibling task t1_sib in ACME/R1 using its own agreement/quote/reminder/handoff/chat
    acme_r1["documents"].append(
        helpers.make_doc(
            "doc_ag_sib",
            org="ACME",
            room="R1",
            kind="agreement",
            docket="dk_sib",
            status="signed",
            text=helpers.make_agreement_text(lot="LOT-13"),
        )
    )
    acme_r1["tasks"].append(
        helpers.make_task(
            "t1_sib",
            org="ACME",
            room="R1",
            source="doc_ag_sib",
            origin="m_origin",
            owner="st_owner",
        )
    )
    acme_r1["handoffs"].append(
        helpers.make_handoff("ho_sib", org="ACME", room="R1", task="t1_sib", to="st_backup")
    )
    acme_r1["reminders"].append(
        helpers.make_reminder("rem_sib", org="ACME", room="R1", task="t1_sib")
    )
    acme_r1["chat"].append(
        helpers.make_chat("ch_sib", org="ACME", room="R1", link="t1_sib", text="Normal note")
    )

    acme_r2 = helpers.make_base_tables(
        org="ACME",
        room="R2",
        include_handoff=True,
        include_chat=True,
    )
    # Avoid duplicating staff in ACME and avoid ID collisions across rooms for tasks
    acme_r2["staff"] = []
    acme_r2["tasks"][0]["id"] = "t2"
    acme_r2["handoffs"][0]["task"] = "t2"
    acme_r2["reminders"][0]["task"] = "t2"
    acme_r2["chat"][0]["link"] = "t2"

    beta_r1 = helpers.make_base_tables(
        org="BETA",
        room="R1",
        include_handoff=True,
        include_chat=True,
    )
    beta_r1["tasks"][0]["id"] = "t3"
    beta_r1["handoffs"][0]["task"] = "t3"
    beta_r1["reminders"][0]["task"] = "t3"
    beta_r1["chat"][0]["link"] = "t3"

    tables = _merge_tables(acme_r1, acme_r2, beta_r1)
    questions = [
        helpers.make_question("q_t1", org="ACME", viewer="st_lead", task="t1"),
        helpers.make_question("q_t1_sib", org="ACME", viewer="st_lead", task="t1_sib"),
        helpers.make_question("q_t2", org="ACME", viewer="st_lead", task="t2"),
        helpers.make_question("q_t3", org="BETA", viewer="st_lead", task="t3"),
    ]
    return tables, questions


class TestTolerantMode(unittest.TestCase):
    def _run_solve(self, *args: str) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(helpers.RENEWAL_DIR / "solve.py"), *args]
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    def test_utf8_bom_strict_and_tolerant_and_no_bom_output(self) -> None:
        tables = helpers.make_base_tables()
        questions = [helpers.make_question("q1")]
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            _write_dataset(folder, tables, questions, bom_files={"documents", "questions"})

            # Strict load handles BOM transparently
            loaded_strict = solve.load_tables(folder, strict=True)
            q_strict = solve.load_questions(folder, strict=True)
            self.assertIsInstance(loaded_strict, solve.LoadedTables)
            self.assertIsInstance(q_strict, solve.LoadedQuestions)
            self.assertEqual(loaded_strict.quarantine, [])
            self.assertEqual(q_strict.quarantine, [])
            self.assertEqual(len(loaded_strict["documents"]), len(tables["documents"]))
            self.assertEqual(q_strict.line_numbers, [1])

            # Tolerant load handles BOM transparently
            loaded_tol = solve.load_tables(folder, strict=False)
            q_tol = solve.load_questions(folder, strict=False)
            self.assertEqual(loaded_tol.quarantine, [])
            self.assertEqual(q_tol.quarantine, [])
            self.assertEqual(loaded_tol["documents"], loaded_strict["documents"])

            # Empty BOM-only JSONL file
            (folder / "chat.jsonl").write_bytes(b"\xef\xbb\xbf")
            self.assertEqual(solve.load_tables(folder, strict=True)["chat"], [])
            self.assertEqual(solve.load_tables(folder, strict=False)["chat"], [])

            # Output written via -o has NO UTF-8 BOM in strict, tolerant, and naive+tolerant
            out_strict = folder / "out_strict.jsonl"
            out_tol = folder / "out_tol.jsonl"
            out_naive_tol = folder / "out_naive_tol.jsonl"
            for extra_flags, out_path in (
                ([], out_strict),
                (["--tolerant"], out_tol),
                (["--naive", "--tolerant"], out_naive_tol),
            ):
                proc = self._run_solve(str(folder), *extra_flags, "-o", str(out_path))
                self.assertEqual(proc.returncode, 0, proc.stderr)
                raw_out = out_path.read_bytes()
                self.assertFalse(raw_out.startswith(b"\xef\xbb\xbf"))
                self.assertTrue(raw_out.startswith(b'{"q":'))
            self.assertEqual(out_strict.read_text(encoding="utf-8"), out_tol.read_text(encoding="utf-8"))
            self.assertEqual(out_strict.read_text(encoding="utf-8"), out_naive_tol.read_text(encoding="utf-8"))

    def test_malformed_json_bad_utf8_and_non_dict_lines_fail_closed_global(self) -> None:
        tables, questions = _make_scoped_fixture()
        all_null = {g: None for g in solve.GROUPS}

        for fault_name, table_name, bad_bytes in (
            (
                "malformed_json",
                "documents",
                b'{"id":"bad_doc","org":"ACME","text":"Private alice@secret.example INR 9,50,000"\n',
            ),
            (
                "bad_utf8",
                "chat",
                b'\xff\xfe{"id":"bad_utf8","org":"ACME","text":"Secret chat message"}\n',
            ),
            (
                "non_dict_json",
                "mail",
                b'["not", "a", "dict", "alice@secret.example"]\n',
            ),
        ):
            with self.subTest(fault=fault_name):
                with tempfile.TemporaryDirectory() as td:
                    folder = Path(td)
                    _write_dataset(folder, tables, questions)
                    target = folder / f"{table_name}.jsonl"
                    lines = target.read_bytes().splitlines(keepends=True)
                    # Insert corrupt line at physical line 2 (keep line 1 valid)
                    new_bytes = lines[0] + bad_bytes + b"".join(lines[1:])
                    target.write_bytes(new_bytes)

                    with self.assertRaises(Exception):
                        solve.load_tables(folder, strict=True)

                    loaded = solve.load_tables(folder, strict=False)
                    self.assertEqual(len(loaded.quarantine), 1)
                    self.assertEqual(loaded.quarantine[0]["table"], table_name)
                    self.assertEqual(loaded.quarantine[0]["line"], 2)

                    ctx = solve.prepare(loaded, strict=False)
                    solve.register_questions(ctx, questions, strict=False)
                    self.assertTrue(ctx.fail_closed_global)
                    for q in questions:
                        self.assertEqual(solve.answer(q, ctx), all_null)
                        expl = solve.explain_question(q, ctx)
                        self.assertIn("fail-closed", expl)
                        self.assertNotIn("LOT-12", expl)

                    # --naive --tolerant must also fail-close globally
                    proc = self._run_solve(str(folder), "--naive", "--tolerant")
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    out_rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
                    self.assertEqual(len(out_rows), len(questions))
                    for row in out_rows:
                        for g in solve.GROUPS:
                            self.assertIsNone(row[g])

    def test_parsed_invalid_and_conflicting_records_scoped_fail_closed_all_tables(self) -> None:
        base_tables, questions = _make_scoped_fixture()
        base_ctx = solve.prepare(helpers.clone_tables(base_tables), strict=True)
        baseline = {q["id"]: solve.answer(q, base_ctx) for q in questions}
        for qid, ans in baseline.items():
            self.assertIsNotNone(ans["agreement"], f"Baseline {qid} should have an agreement")
        all_null = {g: None for g in solve.GROUPS}

        def _check_scope(
            name: str,
            mutator: Any,
            expected_denied: set[str],
            expected_allowed: set[str],
            *,
            expect_global: bool = False,
        ) -> None:
            with self.subTest(case=name):
                tables = helpers.clone_tables(base_tables)
                mutator(tables)

                # Strict prepare raises ValueError
                with self.assertRaises(ValueError):
                    solve.prepare(helpers.clone_tables(tables), strict=True)

                # Tolerant prepare isolates only expected_denied
                ctx = solve.prepare(helpers.clone_tables(tables), strict=False)
                solve.register_questions(ctx, questions, strict=False)
                self.assertTrue(ctx.quarantine)
                self.assertEqual(ctx.fail_closed_global, expect_global)

                deduped_tol, guard_ctx = solve._dedupe_tables_tolerant(helpers.clone_tables(tables))

                for q in questions:
                    ans = solve.answer(q, ctx)
                    naive_ans = solve.answer_naive(q, deduped_tol, context=guard_ctx)
                    self.assertEqual(ans, naive_ans)
                    if q["id"] in expected_denied:
                        self.assertEqual(ans, all_null, f"{name}: {q['id']} should be fail-closed")
                    else:
                        self.assertIn(q["id"], expected_allowed)
                        self.assertEqual(ans, baseline[q["id"]], f"{name}: {q['id']} should stay valid")

        # 1-5: Room-scoped tables (access, policy, signoffs, documents, mail) -> deny ACME/R1 (q_t1, q_t1_sib)
        for tbl, bad_rec in (
            ("access", {"id": "acc_bad", "org": "ACME", "room": "R1", "at": "bad-ts", "viewer": "st_lead", "state": "grant"}),
            ("policy", {"id": "pol_bad", "org": "ACME", "room": "R1", "at": "bad-ts", "vp": "st_vp", "finance": "st_fin", "max_bps": 500, "year_one_limit": 1500000}),
            ("signoffs", {"id": "so_bad", "org": "ACME", "room": "R1", "at": "bad-ts", "quote": "doc_q1", "by": "st_vp", "decision": "approved"}),
            ("documents", {"id": "doc_bad", "org": "ACME", "room": "R1", "at": "bad-ts", "effective": "2026-12-01T10:00+05:30", "kind": "amendment"}),
            ("mail", {"id": "m_bad", "org": "ACME", "room": "R1", "at": "bad-ts", "files": []}),
        ):
            _check_scope(
                f"{tbl}_invalid",
                lambda ts, t=tbl, r=bad_rec: ts[t].append(r),
                {"q_t1", "q_t1_sib"},
                {"q_t2", "q_t3"},
            )
            _check_scope(
                f"{tbl}_conflict",
                lambda ts, t=tbl: ts[t].append({**copy.deepcopy(ts[t][0]), "at": "2026-12-14T08:01+05:30"}),
                {"q_t1", "q_t1_sib"},
                {"q_t2", "q_t3"},
            )

        # 6: tasks -> task-scoped (deny only q_t1, keep q_t1_sib in same room R1!)
        _check_scope(
            "tasks_invalid",
            lambda ts: ts["tasks"].append({"id": "t1", "org": "ACME", "room": "R1", "at": "bad-ts", "due": "2026-12-14T15:30+05:30", "source": "doc_ag1", "owner": "st_owner"}),
            {"q_t1"},
            {"q_t1_sib", "q_t2", "q_t3"},
        )
        _check_scope(
            "tasks_conflict",
            lambda ts: ts["tasks"].append({**copy.deepcopy(ts["tasks"][0]), "owner": "st_backup"}),
            {"q_t1"},
            {"q_t1_sib", "q_t2", "q_t3"},
        )

        # 7-8: handoffs & reminders -> task-scoped (invalid denies target task; conflict denies both old & new task)
        for tbl in ("handoffs", "reminders"):
            _check_scope(
                f"{tbl}_invalid",
                lambda ts, t=tbl: ts[t].append({"id": f"{t}_bad", "org": "ACME", "room": "R1", "at": "bad-ts", "task": "t1", "to": "st_backup", "owner": "st_owner", "due": "2026-12-14T15:15+05:30"}),
                {"q_t1"},
                {"q_t1_sib", "q_t2", "q_t3"},
            )
            _check_scope(
                f"{tbl}_conflict_old_and_new_task",
                lambda ts, t=tbl: ts[t].append({**copy.deepcopy(ts[t][0]), "task": "t1_sib"}),
                {"q_t1", "q_t1_sib"},
                {"q_t2", "q_t3"},
            )

        # 9: chat -> invalid falls back to room; conflict with both valid links denies both tasks
        _check_scope(
            "chat_invalid",
            lambda ts: ts["chat"].append({"id": "ch_bad", "org": "ACME", "room": "R1", "at": "bad-ts", "writer": "st_vp", "link": "t1", "text": "private secret"}),
            {"q_t1", "q_t1_sib"},
            {"q_t2", "q_t3"},
        )
        _check_scope(
            "chat_conflict_both_links",
            lambda ts: ts["chat"].append({**copy.deepcopy(ts["chat"][0]), "link": "t1_sib"}),
            {"q_t1", "q_t1_sib"},
            {"q_t2", "q_t3"},
        )
        _check_scope(
            "chat_conflict_null_link_falls_back_to_room",
            lambda ts: ts["chat"].append({**copy.deepcopy(ts["chat"][0]), "link": None}),
            {"q_t1", "q_t1_sib"},
            {"q_t2", "q_t3"},
        )

        # 10: staff -> org-scoped (denies all ACME tasks q_t1, q_t1_sib, q_t2; keeps BETA q_t3!)
        _check_scope(
            "staff_invalid",
            lambda ts: ts["staff"].append({"id": "st_bad", "org": "ACME", "email": 123}),
            {"q_t1", "q_t1_sib", "q_t2"},
            {"q_t3"},
        )
        _check_scope(
            "staff_conflict",
            lambda ts: ts["staff"].append({**copy.deepcopy(ts["staff"][0]), "name": "Different Name"}),
            {"q_t1", "q_t1_sib", "q_t2"},
            {"q_t3"},
        )

        # Missing org -> global fail-closed
        _check_scope(
            "missing_org_global",
            lambda ts: ts["chat"].append({"id": "ch_no_org", "room": "R1", "at": "2026-12-14T11:00+05:30", "writer": "st_vp"}),
            {"q_t1", "q_t1_sib", "q_t2", "q_t3"},
            set(),
            expect_global=True,
        )

    def test_secret_redaction_in_quarantine_and_stderr(self) -> None:
        secret_email = "secret.supplier@hidden-vendor.example"
        secret_inr = "INR 98,76,543"
        secret_chat = "TOP_SECRET_PRIVATE_CHAT_BODY"

        # Dict preview redaction
        d_prev = solve._safe_raw_preview(
            {
                "id": "ch_1",
                "org": "ACME",
                "room": "R1",
                "at": "2026-12-14T11:00+05:30",
                "status": f"bad {secret_email} {secret_inr}",
                "text": secret_chat,
                "email": secret_email,
                "writer": "st_vp",
                "body": f"Pay {secret_inr}",
            },
            "chat",
        )
        self.assertLessEqual(len(d_prev), 120)
        for leaked in (secret_email, "98,76,543", secret_chat, "st_vp"):
            self.assertNotIn(leaked, d_prev)

        # Raw string & bytes preview redaction
        raw_str = f'{{"id":"m1","org":"ACME","sender":"{secret_email}","body":"{secret_chat} {secret_inr}","to":"{secret_email}"'
        for raw_in in (raw_str, raw_str.encode("utf-8") + b"\xff"):
            s_prev = solve._safe_raw_preview(raw_in, "mail")
            self.assertLessEqual(len(s_prev), 120)
            for leaked in (secret_email, "98,76,543", secret_chat):
                self.assertNotIn(leaked, s_prev)

        # End-to-end quarantine + CLI stderr redaction
        tables, questions = _make_scoped_fixture()
        tables["chat"].append(
            {
                "id": "ch_leak",
                "org": "ACME",
                "room": "R1",
                "at": "not-a-ts",
                "writer": "st_vp",
                "text": f"{secret_chat} {secret_email} {secret_inr}",
                "link": "t1",
            }
        )
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            _write_dataset(folder, tables, questions)
            loaded = solve.load_tables(folder, strict=False)
            ctx = solve.prepare(loaded, strict=False)
            self.assertEqual(len(ctx.quarantine), 1)
            preview = ctx.quarantine[0]["raw_preview"]
            self.assertLessEqual(len(preview), 120)
            for leaked in (secret_email, "98,76,543", secret_chat):
                self.assertNotIn(leaked, preview)

            proc = self._run_solve(str(folder), "--tolerant")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            for leaked in (secret_email, "98,76,543", secret_chat):
                self.assertNotIn(leaked, proc.stderr)
                self.assertNotIn(leaked, proc.stdout)

    def test_tolerant_apply_event_quarantine_affected_questions_and_duplicate_idempotency(self) -> None:
        tables, questions = _make_scoped_fixture()
        ctx = solve.prepare(helpers.clone_tables(tables), strict=False)
        solve.register_questions(ctx, questions, strict=False)
        baseline = {q["id"]: solve.answer(q, ctx) for q in questions}
        all_null = {g: None for g in solve.GROUPS}

        # 1. Identical duplicate remains idempotent
        dup_res = solve.apply_event(ctx, "documents", copy.deepcopy(tables["documents"][0]), strict=False)
        self.assertTrue(dup_res["duplicate"])
        self.assertFalse(dup_res["conflict"])
        self.assertFalse(dup_res["quarantined"])
        self.assertEqual(dup_res["affected_tasks"], [])
        self.assertEqual(dup_res["affected_questions"], [])
        self.assertEqual({q["id"]: solve.answer(q, ctx) for q in questions}, baseline)

        # 2. Invalid event quarantines without mutating seen/records_by_key/tables, marks room fail-closed
        seen_snap = copy.deepcopy(ctx.seen)
        rbk_snap = copy.deepcopy(ctx.records_by_key)
        tables_snap = copy.deepcopy(ctx.tables)
        bad_doc = helpers.make_doc("doc_bad_live", org="ACME", room="R1", at="bad-ts")
        ev_bad = solve.apply_event(ctx, "documents", bad_doc, strict=False, line_no=42)
        self.assertFalse(ev_bad["duplicate"])
        self.assertFalse(ev_bad["conflict"])
        self.assertTrue(ev_bad["quarantined"])
        self.assertEqual(ev_bad["id"], "doc_bad_live")
        self.assertEqual(set(ev_bad["affected_questions"]), {"q_t1", "q_t1_sib"})
        self.assertEqual(ctx.seen, seen_snap)
        self.assertEqual(ctx.records_by_key, rbk_snap)
        self.assertEqual(ctx.tables, tables_snap)
        self.assertEqual(ctx.quarantine[-1]["line"], 42)
        self.assertEqual(solve.answer(questions[0], ctx), all_null)
        self.assertEqual(solve.answer(questions[1], ctx), all_null)
        self.assertEqual(solve.answer(questions[2], ctx), baseline["q_t2"])
        self.assertEqual(solve.answer(questions[3], ctx), baseline["q_t3"])

        # 3. Conflicting handoff on ACME/R2 (t2) quarantines without mutation and reports affected_questions
        ctx2 = solve.prepare(helpers.clone_tables(tables), strict=False)
        solve.register_questions(ctx2, questions, strict=False)
        seen_snap2 = copy.deepcopy(ctx2.seen)
        rbk_snap2 = copy.deepcopy(ctx2.records_by_key)
        tables_snap2 = copy.deepcopy(ctx2.tables)
        orig_ho_r2 = next(h for h in tables["handoffs"] if h["org"] == "ACME" and h["room"] == "R2")
        conflict_ho = copy.deepcopy(orig_ho_r2)
        conflict_ho["to"] = "st_lead"
        ev_conf = solve.apply_event(ctx2, "handoffs", conflict_ho, strict=False)
        self.assertFalse(ev_conf["duplicate"])
        self.assertTrue(ev_conf["conflict"])
        self.assertTrue(ev_conf["quarantined"])
        self.assertEqual(ev_conf["affected_tasks"], ["t2"])
        self.assertEqual(ev_conf["affected_questions"], ["q_t2"])
        self.assertEqual(ctx2.seen, seen_snap2)
        self.assertEqual(ctx2.records_by_key, rbk_snap2)
        self.assertEqual(ctx2.tables, tables_snap2)
        self.assertEqual(solve.answer(questions[2], ctx2), all_null)
        self.assertEqual(solve.answer(questions[0], ctx2), baseline["q_t1"])
        self.assertEqual(solve.answer(questions[3], ctx2), baseline["q_t3"])

        # 4. Unknown table / non-dict event in tolerant mode returns quarantined result without raising
        ev_unk = solve.apply_event(ctx2, "unknown_tbl", {"id": "x1", "org": "BETA"}, strict=False)
        self.assertTrue(ev_unk["quarantined"])
        self.assertEqual(ev_unk["affected_questions"], ["q_t3"])
        self.assertEqual(solve.answer(questions[3], ctx2), all_null)

    def test_cli_tolerant_question_failure_isolation_and_naive_symmetry(self) -> None:
        tables = helpers.make_base_tables()
        valid_q = helpers.make_question("q_valid")
        bad_ts_q = helpers.make_question("q_bad_at", at="not-an-iso-ts")
        no_id_q = {"org": "ACME", "viewer": "st_lead", "task": "t1", "at": "2026-12-14T14:00+05:30"}

        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            _write_dataset(folder, tables, [valid_q])
            # Mix valid, missing-id, invalid-ts, and corrupt JSON line in questions.jsonl
            q_lines = [
                json.dumps(valid_q),
                json.dumps(no_id_q),
                "{corrupt question json alice@secret.example INR 50,000",
                json.dumps(bad_ts_q),
            ]
            (folder / "questions.jsonl").write_text("\n".join(q_lines) + "\n", encoding="utf-8")

            proc_idx = self._run_solve(str(folder), "--tolerant")
            proc_naive = self._run_solve(str(folder), "--naive", "--tolerant")
            for proc in (proc_idx, proc_naive):
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("[quarantine]", proc.stderr)
                self.assertIn("q_bad_at", proc.stderr)
                self.assertNotIn("alice@secret.example", proc.stderr)
                self.assertNotIn("50,000", proc.stderr)

                out_rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
                # no_id_q and corrupt line skipped; valid_q and bad_ts_q emitted
                self.assertEqual([r["q"] for r in out_rows], ["q_valid", "q_bad_at"])
                self.assertIsNotNone(out_rows[0]["agreement"])
                for g in solve.GROUPS:
                    self.assertIsNone(out_rows[1][g])

            self.assertEqual(proc_idx.stdout, proc_naive.stdout)

    def test_format_answer_row_single_call(self) -> None:
        tables = helpers.make_base_tables()
        ctx = solve.prepare(tables)
        q = helpers.make_question("q1")
        res = solve.answer(q, ctx)
        row_str = solve.format_answer_row("q1", res)
        parsed = json.loads(row_str)
        self.assertEqual(list(parsed.keys()), ["q", *solve.GROUPS])
        self.assertEqual(parsed["q"], "q1")
        for g in solve.GROUPS:
            self.assertEqual(parsed[g], res[g])


if __name__ == "__main__":
    unittest.main()

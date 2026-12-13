"""Deterministic test suite for Renewal/ui/engine_adapter.py and Renewal/dashboard.py."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from streamlit.testing.v1 import AppTest

RENEWAL_DIR = Path(__file__).resolve().parent.parent
if str(RENEWAL_DIR) not in sys.path:
    sys.path.insert(0, str(RENEWAL_DIR))

import agent  # noqa: E402
import solve  # noqa: E402
from ui import engine_adapter  # noqa: E402

DASHBOARD_PATH = str(RENEWAL_DIR / "dashboard.py")


def _find_question(questions: list[dict], qid: str) -> dict:
    for q in questions:
        if q.get("id") == qid:
            return q
    raise KeyError(f"Question {qid!r} not found")


def _rendered_text(at: AppTest) -> str:
    parts: list[str] = []
    for elem in at.markdown:
        parts.append(str(elem.value))
    for elem in at.info:
        parts.append(str(elem.value))
    for elem in at.warning:
        parts.append(str(elem.value))
    for elem in at.error:
        parts.append(str(elem.value))
    for elem in at.success:
        parts.append(str(elem.value))
    for elem in at.code:
        parts.append(str(elem.value))
    for elem in at.caption:
        parts.append(str(elem.value))
    return "\n".join(parts)


class TestDashboardAdapterAndApp(unittest.TestCase):
    raw_1k: dict
    raw_10k: dict

    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_1k = engine_adapter.load_raw_dataset("1000")
        cls.raw_10k = engine_adapter.load_raw_dataset("10000")

    def _new_ctx_1k(self) -> solve.Context:
        return engine_adapter.create_session_context(
            self.raw_1k["tables"], self.raw_1k["questions"]
        )

    def _new_ctx_10k(self) -> solve.Context:
        return engine_adapter.create_session_context(
            self.raw_10k["tables"], self.raw_10k["questions"]
        )

    def test_01_pune_opening_decision_matches_solve_answer(self) -> None:
        ctx = self._new_ctx_1k()
        q = _find_question(self.raw_1k["questions"], "x29e267e6f08b")
        expected = solve.answer(q, ctx)
        eval_res = engine_adapter.evaluate_question(ctx, q)

        self.assertTrue(eval_res["authorized"])
        self.assertEqual(eval_res["org"], "TW")
        self.assertEqual(eval_res["task_id"], "x79d7179279ab")
        self.assertEqual(eval_res["answer"], expected)
        self.assertEqual(
            eval_res["json_payload"],
            {"q": "x29e267e6f08b", **{g: expected[g] for g in solve.GROUPS}},
        )
        self.assertEqual(eval_res["answer"]["followup"]["state"], "overdue")
        self.assertEqual(eval_res["answer"]["next"]["action"], "request_hold")
        self.assertEqual(eval_res["owner"], "x3a55a8c76652")
        self.assertTrue(eval_res["draft_safe"])
        self.assertIsNotNone(eval_res["supplier_draft"])

    def test_02_both_datasets_load_and_select_defaults(self) -> None:
        self.assertEqual(self.raw_1k["dataset_key"], "1000")
        self.assertEqual(self.raw_1k["question_count"], 121)
        self.assertEqual(self.raw_10k["dataset_key"], "10000")
        self.assertEqual(self.raw_10k["question_count"], 1201)

        ctx_1k = self._new_ctx_1k()
        ctx_10k = self._new_ctx_10k()

        d1k = engine_adapter.resolve_default_selection(ctx_1k, self.raw_1k["questions"], "1000")
        d10k = engine_adapter.resolve_default_selection(ctx_10k, self.raw_10k["questions"], "10000")

        self.assertEqual(d1k["question_id"], "x29e267e6f08b")
        self.assertEqual(d1k["org"], "TW")
        self.assertEqual(d1k["viewer"], engine_adapter.QUESTION_DEFAULT_VIEWER)

        self.assertEqual(d10k["question_id"], "x3f117b2f2c07")
        self.assertEqual(d10k["org"], "TW")
        self.assertEqual(d10k["viewer"], engine_adapter.QUESTION_DEFAULT_VIEWER)

        self.assertTrue(
            engine_adapter.evaluate_question(
                ctx_1k, _find_question(self.raw_1k["questions"], d1k["question_id"])
            )["authorized"]
        )
        self.assertTrue(
            engine_adapter.evaluate_question(
                ctx_10k, _find_question(self.raw_10k["questions"], d10k["question_id"])
            )["authorized"]
        )

    def test_03_revoked_viewer_returns_all_null_and_redacted_explanation(self) -> None:
        ctx = self._new_ctx_1k()
        q_open = _find_question(self.raw_1k["questions"], "x29e267e6f08b")
        task_rec = ctx.tasks_by_key[("TW", "x79d7179279ab")]

        eval_rev = engine_adapter.evaluate_question(
            ctx, q_open, viewer_override="xae53c8ef8e92"
        )
        self.assertFalse(eval_rev["authorized"])
        self.assertEqual(eval_rev["answer"], {g: None for g in solve.GROUPS})
        self.assertEqual(
            eval_rev["json_payload"],
            {"q": "x29e267e6f08b", **{g: None for g in solve.GROUPS}},
        )
        for field in (
            "task_id",
            "task_title",
            "task_summary",
            "room",
            "owner",
            "owner_label",
            "question_text",
            "supplier_draft",
        ):
            self.assertIsNone(eval_rev[field], f"Expected {field} to be None for revoked viewer")

        self.assertTrue(eval_rev["draft_safe"])
        self.assertIn("Access denied or unauthorized", eval_rev["explanation"])
        self.assertIn("No task details disclosed", eval_rev["explanation"])
        self.assertNotIn(task_rec["room"], eval_rev["explanation"])
        self.assertNotIn(task_rec["title"], eval_rev["explanation"])

    def test_04_viewer_switch_clears_protected_session_state(self) -> None:
        session_state = {
            "nav_view": "Live Event Simulator",
            "dataset_choice": "1000",
        }
        for key in engine_adapter.PROTECTED_SESSION_KEYS:
            session_state[key] = f"sensitive_{key}"

        engine_adapter.clear_protected_session_state(session_state)

        for key in engine_adapter.PROTECTED_SESSION_KEYS:
            self.assertNotIn(key, session_state)
        self.assertEqual(session_state["nav_view"], "Live Event Simulator")
        self.assertEqual(session_state["dataset_choice"], "1000")

    def test_05_task_selector_masks_metadata_for_unauthorized_viewer(self) -> None:
        ctx = self._new_ctx_1k()
        tasks_unauth = engine_adapter.list_tasks_for_org(
            ctx, self.raw_1k["questions"], "TW", viewer_override="xae53c8ef8e92"
        )
        tasks_auth = engine_adapter.list_tasks_for_org(
            ctx, self.raw_1k["questions"], "TW", viewer_override="xaa10b75e30fd"
        )

        pune_unauth = next(t for t in tasks_unauth if t["task_id"] == "x79d7179279ab")
        pune_auth = next(t for t in tasks_auth if t["task_id"] == "x79d7179279ab")

        self.assertTrue(pune_auth["authorized"])
        self.assertIsNotNone(pune_auth["title"])
        self.assertIn(pune_auth["title"], pune_auth["label"])

        self.assertFalse(pune_unauth["authorized"])
        self.assertIsNone(pune_unauth["title"])
        self.assertEqual(pune_unauth["label"], "x79d7179279ab · Restricted (access denied)")
        self.assertNotIn(pune_auth["title"], pune_unauth["label"])

    def test_06_timeline_chronological_and_isolation_across_stops(self) -> None:
        ctx = self._new_ctx_1k()
        stops = engine_adapter.build_task_timeline(ctx, "TW", "x79d7179279ab")
        self.assertEqual(len(stops), 7)

        # Strictly chronological ordering (tie-break by question_id)
        sort_keys = [(s["at_sec"], s["question_id"]) for s in stops]
        self.assertEqual(sort_keys, sorted(sort_keys))

        # Stop 1 is unauthorized viewer xae53c8ef8e92
        s0 = stops[0]
        self.assertEqual(s0["question_id"], "x1c2d4486a21a")
        self.assertFalse(s0["authorized"])
        self.assertEqual(s0["structured_diff"], [])
        self.assertEqual(s0["diff_summary"], ["  - (redacted: unauthorized stop)"])

        # Stop 2 is authorized; must compare against prev_auth_res=None, never against Stop 1
        s1 = stops[1]
        self.assertEqual(s1["question_id"], "x29e267e6f08b")
        self.assertTrue(s1["authorized"])
        self.assertEqual(
            s1["structured_diff"],
            engine_adapter.compute_structured_group_diff(None, s1["eval"]["answer"]),
        )
        # Direct diff against unauthorized stop must always return []
        self.assertEqual(
            engine_adapter.compute_structured_group_diff(s0["eval"]["answer"], s1["eval"]["answer"]),
            [],
        )

        # Stop 3 diffs against Stop 2 (owner handoff)
        s2 = stops[2]
        self.assertTrue(s2["authorized"])
        diff_fields = {(r["group"], r["field"]) for r in s2["structured_diff"]}
        self.assertIn(("followup", "owner"), diff_fields)

    def test_07_evidence_inspector_authorized_vs_unauthorized(self) -> None:
        ctx = self._new_ctx_1k()
        q_open = _find_question(self.raw_1k["questions"], "x29e267e6f08b")
        q_sec = solve.parse_ts_sec(q_open["at"])

        auth_insp = engine_adapter.build_evidence_inspection(ctx, q_open)
        self.assertTrue(auth_insp["authorized"])
        room = auth_insp["room"]
        self.assertIsNotNone(auth_insp["winning"]["agreement"])
        self.assertIsNotNone(auth_insp["winning"]["quotation"])
        self.assertIsNotNone(auth_insp["winning"]["policy"])

        # Strict (org, room, at <= q_sec) scope verification across all returned records
        for tbl, recs in auth_insp["room_records"].items():
            for rec in recs:
                self.assertEqual(rec.get("org"), "TW", f"Cross-org leak in {tbl}")
                self.assertEqual(rec.get("room"), room, f"Cross-room leak in {tbl}")
                self.assertLessEqual(
                    solve.parse_ts_sec(rec["at"]),
                    q_sec,
                    f"Future record leak in {tbl}: {rec.get('id')}",
                )

        unauth_insp = engine_adapter.build_evidence_inspection(
            ctx, q_open, viewer_override="xae53c8ef8e92"
        )
        self.assertFalse(unauth_insp["authorized"])
        self.assertEqual(unauth_insp["winning"], {})
        self.assertEqual(unauth_insp["rejected_by_category"], {})
        self.assertEqual(unauth_insp["sections"], {})
        self.assertEqual(unauth_insp["room_records"], {})

    def test_08_capacity_only_draft_safety_and_null_guard(self) -> None:
        self.assertIsNone(engine_adapter.build_safe_supplier_draft(None))
        self.assertIsNone(
            engine_adapter.build_safe_supplier_draft({g: None for g in solve.GROUPS})
        )

        ctx = self._new_ctx_1k()
        q_hold = _find_question(self.raw_1k["questions"], "x29e267e6f08b")
        ev_hold = engine_adapter.evaluate_question(ctx, q_hold)
        self.assertIsNotNone(ev_hold["supplier_draft"])
        self.assertIn(
            f"HOLD {ev_hold['answer']['agreement']['lot']} /",
            ev_hold["supplier_draft"],
        )
        ok, _ = engine_adapter.verify_supplier_draft_safety(
            ev_hold["supplier_draft"], ev_hold["answer"]
        )
        self.assertTrue(ok)

        # Unsafe leaked draft must fail verification
        bad_draft = f"{ev_hold['supplier_draft']} INR 1,344,000 182 bps approval limit"
        bad_ok, _ = engine_adapter.verify_supplier_draft_safety(bad_draft, ev_hold["answer"])
        self.assertFalse(bad_ok)

        # Non-request_hold stops suppress supplier drafts cleanly
        for non_hold_qid in ("x6f6af0e1c895", "x708fb3f590a1"):
            ev_other = engine_adapter.evaluate_question(
                ctx, _find_question(self.raw_1k["questions"], non_hold_qid)
            )
            self.assertIsNone(ev_other["supplier_draft"])
            self.assertTrue(ev_other["draft_safe"])

    def test_09_live_vp_pause_resume_affected_vs_changed_counts(self) -> None:
        ctx = self._new_ctx_1k()
        q = _find_question(self.raw_1k["questions"], "x29e267e6f08b")

        caps0 = engine_adapter.inspect_live_capabilities(ctx, q)
        self.assertTrue(caps0["can_vp_pause"])
        self.assertFalse(caps0["can_vp_resume"])

        tbl_p, ev_p, _ = engine_adapter.build_live_event(ctx, q, "vp_pause")
        res_p = engine_adapter.apply_live_event_and_diff(ctx, q, tbl_p, ev_p)

        self.assertTrue(res_p["authorized"])
        self.assertFalse(res_p["duplicate"])
        self.assertEqual(res_p["store_after"], res_p["store_before"] + 1)
        self.assertGreater(res_p["affected_questions_count"], 0)
        self.assertGreater(res_p["changed_questions_count"], 0)
        self.assertLessEqual(
            res_p["changed_questions_count"], res_p["affected_questions_count"]
        )
        self.assertTrue(res_p["after_answer"]["approval"]["paused"])
        self.assertEqual(res_p["after_answer"]["next"]["action"], "pause_contact")
        self.assertIsNone(res_p["after_draft"])

        caps1 = engine_adapter.inspect_live_capabilities(ctx, q)
        self.assertFalse(caps1["can_vp_pause"])
        self.assertTrue(caps1["can_vp_resume"])

        tbl_r, ev_r, _ = engine_adapter.build_live_event(ctx, q, "vp_resume")
        res_r = engine_adapter.apply_live_event_and_diff(ctx, q, tbl_r, ev_r)
        self.assertFalse(res_r["duplicate"])
        self.assertFalse(res_r["after_answer"]["approval"]["paused"])
        self.assertEqual(res_r["after_answer"]["next"]["action"], "request_hold")
        self.assertIsNotNone(res_r["after_draft"])
        self.assertGreater(res_r["changed_questions_count"], 0)

    def test_10_live_duplicate_replay_idempotency(self) -> None:
        ctx = self._new_ctx_1k()
        q = _find_question(self.raw_1k["questions"], "x29e267e6f08b")

        tbl_p, ev_p, summary_p = engine_adapter.build_live_event(ctx, q, "vp_pause")
        engine_adapter.apply_live_event_and_diff(ctx, q, tbl_p, ev_p)

        tbl_dup, ev_dup, _ = engine_adapter.build_live_event(
            ctx,
            q,
            "duplicate_replay",
            last_event={"table": tbl_p, "record": ev_p, "summary": summary_p},
        )
        res_dup = engine_adapter.apply_live_event_and_diff(ctx, q, tbl_dup, ev_dup)

        self.assertTrue(res_dup["duplicate"])
        self.assertFalse(res_dup["conflict"])
        self.assertEqual(res_dup["store_before"], res_dup["store_after"])
        self.assertEqual(res_dup["affected_questions_count"], 0)
        self.assertEqual(res_dup["changed_questions_count"], 0)
        self.assertEqual(res_dup["diff_rows"], [])
        self.assertEqual(res_dup["before_answer"], res_dup["after_answer"])

        # Fallback replay with last_event=None also remains idempotent
        tbl_ex, ev_ex, _ = engine_adapter.build_live_event(ctx, q, "duplicate_replay")
        res_ex = engine_adapter.apply_live_event_and_diff(ctx, q, tbl_ex, ev_ex)
        self.assertTrue(res_ex["duplicate"])
        self.assertEqual(res_ex["affected_questions_count"], 0)

    def test_11_live_optional_handoff_receipt_and_access_revoke(self) -> None:
        q = _find_question(self.raw_1k["questions"], "x29e267e6f08b")

        # Accepted handoff
        ctx_h = self._new_ctx_1k()
        tbl_h, ev_h, _ = engine_adapter.build_live_event(ctx_h, q, "accepted_handoff")
        res_h = engine_adapter.apply_live_event_and_diff(ctx_h, q, tbl_h, ev_h)
        self.assertEqual(res_h["after_answer"]["followup"]["handoff"], ev_h["id"])
        self.assertEqual(res_h["after_answer"]["followup"]["owner"], ev_h["to"])
        self.assertNotEqual(
            res_h["before_answer"]["followup"]["owner"],
            res_h["after_answer"]["followup"]["owner"],
        )

        # Valid receipt
        ctx_r = self._new_ctx_1k()
        tbl_r, ev_r, _ = engine_adapter.build_live_event(ctx_r, q, "valid_receipt")
        res_r = engine_adapter.apply_live_event_and_diff(ctx_r, q, tbl_r, ev_r)
        self.assertEqual(res_r["after_answer"]["followup"]["receipt"], ev_r["id"])
        self.assertEqual(res_r["after_answer"]["followup"]["state"], "late")
        self.assertEqual(res_r["after_answer"]["next"]["action"], "closed")
        self.assertEqual(res_r["after_answer"]["next"]["reminder"], "cancel")
        self.assertIsNone(res_r["after_draft"])
        self.assertFalse(engine_adapter.inspect_live_capabilities(ctx_r, q)["can_receipt"])

        # Access revoke
        ctx_a = self._new_ctx_1k()
        tbl_a, ev_a, _ = engine_adapter.build_live_event(ctx_a, q, "access_revoke")
        res_a = engine_adapter.apply_live_event_and_diff(ctx_a, q, tbl_a, ev_a)
        self.assertFalse(res_a["authorized"])
        self.assertTrue(res_a["event"]["redacted"])
        self.assertEqual(res_a["after_answer"], {g: None for g in solve.GROUPS})
        self.assertIsNone(res_a["after_draft"])
        self.assertEqual(res_a["diff_rows"], [])
        self.assertEqual(res_a["affected_questions"], [])

    def test_12_session_context_isolation_reset_and_checks_jsonl_ignored(self) -> None:
        base_ctx = self._new_ctx_1k()
        live_ctx = self._new_ctx_1k()
        q = _find_question(self.raw_1k["questions"], "x29e267e6f08b")
        base_before = copy.deepcopy(solve.answer(q, base_ctx))

        tbl_p, ev_p, _ = engine_adapter.build_live_event(live_ctx, q, "vp_pause")
        res_p = engine_adapter.apply_live_event_and_diff(live_ctx, q, tbl_p, ev_p)

        self.assertTrue(res_p["after_answer"]["approval"]["paused"])
        self.assertFalse(solve.answer(q, base_ctx)["approval"]["paused"])
        self.assertEqual(solve.answer(q, base_ctx), base_before)

        # Reset by building a fresh isolated Context from immutable raw tables
        reset_ctx = self._new_ctx_1k()
        self.assertEqual(solve.answer(q, reset_ctx), base_before)

        # checks.jsonl must be ignored (works when missing and when poisoned)
        src_dir = RENEWAL_DIR / "data" / "1000" / "renewal"
        with tempfile.TemporaryDirectory() as tmpdir:
            custom_dir = Path(tmpdir) / "renewal_copy"
            shutil.copytree(src_dir, custom_dir)
            checks_file = custom_dir / "checks.jsonl"
            if checks_file.exists():
                checks_file.unlink()
            loaded_no_checks = engine_adapter.load_raw_dataset("custom", custom_folder=custom_dir)
            self.assertEqual(loaded_no_checks["question_count"], 121)

            checks_file.write_text("{corrupt non-json checks payload\n", encoding="utf-8")
            loaded_poisoned = engine_adapter.load_raw_dataset("custom", custom_folder=custom_dir)
            self.assertEqual(loaded_poisoned["question_count"], 121)

    def test_13_missing_benchmark_artifacts_graceful_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_dir = Path(tmpdir) / "does_not_exist"
            arts = engine_adapter.load_benchmark_artifacts(missing_dir)
            self.assertEqual(set(arts.keys()), set(engine_adapter.BENCHMARK_FILENAMES.keys()))
            self.assertTrue(all(v is None for v in arts.values()))
            self.assertIsNone(engine_adapter.load_checker_transcript("check_pilot_1000.txt", missing_dir))

            corrupt_dir = Path(tmpdir) / "corrupt"
            corrupt_dir.mkdir()
            (corrupt_dir / "benchmark_1000.json").write_text("{bad json", encoding="utf-8")
            (corrupt_dir / "benchmark_10000.json").write_text("[]", encoding="utf-8")
            (corrupt_dir / "check_pilot_1000.txt").write_text("   \n", encoding="utf-8")
            arts2 = engine_adapter.load_benchmark_artifacts(corrupt_dir)
            self.assertIsNone(arts2["1000"])
            self.assertIsNone(arts2["10000"])
            self.assertIsNone(engine_adapter.load_checker_transcript("check_pilot_1000.txt", corrupt_dir))

        self.assertEqual(engine_adapter.safe_metric_str(None), "Not available")
        self.assertEqual(engine_adapter.safe_metric_str(float("nan")), "Not available")
        self.assertEqual(engine_adapter.safe_metric_str(float("inf")), "Not available")
        self.assertEqual(engine_adapter.safe_metric_str(3.54, "x"), "3.54x")

    def test_14_displayed_metrics_match_benchmark_json_values(self) -> None:
        arts = engine_adapter.load_benchmark_artifacts()
        b1k = arts["1000"]
        b10k = arts["10000"]
        inc = arts["incremental"]
        env = arts["environment"]
        self.assertIsNotNone(b1k)
        self.assertIsNotNone(b10k)
        self.assertIsNotNone(inc)
        self.assertIsNotNone(env)

        at = AppTest.from_file(DASHBOARD_PATH, default_timeout=30)
        at.run()
        at.sidebar.radio(key="nav_view").set_value("Performance & Verification").run()
        self.assertEqual(len(at.exception), 0, f"Unexpected exceptions: {at.exception}")

        rendered = _rendered_text(at)
        self.assertIn(str(b1k["checker"]["entry"]["score"]), rendered)
        self.assertIn(str(b10k["checker"]["entry"]["score"]), rendered)
        self.assertIn(f"{b1k['comparison']['end_to_end_speedup']}x", rendered)
        self.assertIn(f"{b10k['comparison']['end_to_end_speedup']}x", rendered)
        self.assertIn(env["memory_methodology"]["metric_label"], rendered)

        # Verify DataFrame rows match benchmark JSON medians
        df_values = "\n".join(df.value.to_string() for df in at.dataframe)
        self.assertIn(f"{b1k['entry']['median']['query_ms']:.2f}", df_values)
        self.assertIn(f"{b10k['entry']['median']['query_ms']:.2f}", df_values)
        self.assertIn(f"{b10k['process_to_file']['median_sec']:.4f}", df_values)
        chat_10k = inc["datasets"]["10000"]["categories"]["chat"]["median"]
        self.assertIn(f"{chat_10k['speedup_vs_rebuild']:.1f}x", df_values)

    def test_15_apptest_all_6_views_privacy_and_live_sim_smoke(self) -> None:
        at = AppTest.from_file(DASHBOARD_PATH, default_timeout=30)
        at.run()
        self.assertEqual(len(at.exception), 0)

        expected_views = [
            "Decision Overview",
            "Timeline Explorer",
            "Evidence Inspector",
            "Live Event Simulator",
            "Performance & Verification",
            "Architecture & Submission",
        ]
        self.assertEqual(list(at.sidebar.radio(key="nav_view").options), expected_views)

        # Visit every single view and assert zero exceptions
        for view_name in expected_views:
            at.sidebar.radio(key="nav_view").set_value(view_name).run()
            self.assertEqual(len(at.exception), 0, f"Exception in view {view_name}: {at.exception}")

        # Live Event Simulator smoke: VP Pause -> Replay -> VP Resume -> Reset
        at.sidebar.radio(key="nav_view").set_value("Live Event Simulator").run()
        self.assertEqual(len(at.exception), 0)

        at.button(key="sim_btn_vp_pause").click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertTrue(at.session_state["last_live_result"]["after_answer"]["approval"]["paused"])
        self.assertFalse(at.session_state["last_live_result"]["duplicate"])

        at.button(key="sim_btn_replay").click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertTrue(at.session_state["last_live_result"]["duplicate"])
        self.assertEqual(at.session_state["last_live_result"]["changed_questions_count"], 0)

        at.button(key="sim_btn_vp_resume").click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertFalse(at.session_state["last_live_result"]["after_answer"]["approval"]["paused"])

        # Switch viewer to revoked xae53c8ef8e92: clears protected state & hides details
        revoked_opt = next(
            opt
            for opt in at.sidebar.selectbox(key="viewer_select").options
            if opt.startswith("xae53c8ef8e92")
        )
        at.sidebar.selectbox(key="viewer_select").select(revoked_opt).run()
        self.assertEqual(len(at.exception), 0)
        for key in engine_adapter.PROTECTED_SESSION_KEYS:
            self.assertNotIn(key, at.session_state)

        at.sidebar.radio(key="nav_view").set_value("Decision Overview").run()
        self.assertEqual(len(at.exception), 0)
        denied_text = _rendered_text(at)
        self.assertIn("Access Denied", denied_text)
        self.assertIn("ACCESS DENIED", denied_text)
        self.assertNotIn("Five-Group Decision Breakdown", denied_text)

        # Restore default viewer and reset simulator cleanly
        default_opt = at.sidebar.selectbox(key="viewer_select").options[0]
        at.sidebar.selectbox(key="viewer_select").select(default_opt).run()
        at.sidebar.radio(key="nav_view").set_value("Live Event Simulator").run()
        at.button(key="sim_btn_reset").click().run()
        self.assertEqual(len(at.exception), 0)
        for key in engine_adapter.PROTECTED_SESSION_KEYS:
            self.assertNotIn(key, at.session_state)


if __name__ == "__main__":
    unittest.main()

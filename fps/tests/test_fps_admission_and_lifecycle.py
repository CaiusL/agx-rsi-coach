"""Self-contained unit tests for FPS 4-state admission, research_retained lifecycle,
token-cap accounting, L1/L2 prompt clarity, retake qualification validation, and release_key."""

import copy
import inspect
import unittest

from coach import fps_plan, fps_plan_lifecycle, fps_plan_workflow, prompts


def _valid_retake_report(bundle_sha="a" * 64):
    return {
        "release_eligible": True,
        "bundle_sha256": bundle_sha,
        "checks": {key: True for key in fps_plan._RETAKE_REQUIRED_CHECKS},
        "tight_defuses": {"original": 20, "frozen": 14, "candidate": 20},
        "ct_survival": {"original": 25, "candidate": 33},
        "t_plant_routes": 60,
        "default_action_pairs_real_clock": 1318,
        "python": {"name": "pytest", "errors": "0", "failures": "0", "tests": "1538"},
        "evidence_sha256": {"QUALIFICATION.md": "b" * 64},
        "replay_runtime": [
            {
                "ok": True,
                "callback_cpu_overruns": 0,
                "violations": [],
                "seat_cpu_ms": 2005.5,
                "callback_cpu": {"maximum_ms": 12.1},
            }
        ],
    }


class FPSAdmissionPolicyTests(unittest.TestCase):
    def test_classify_admission_four_states(self):
        qualified = fps_plan_workflow.classify_admission(
            {"ok": True, "admissible": True, "gain": True}, experimental=False
        )
        self.assertEqual(qualified["state"], "qualified_improvement")
        self.assertTrue(qualified["passed"])

        exp_ready = fps_plan_workflow.classify_admission(
            {"ok": True, "admissible": True, "gain": False}, experimental=True
        )
        self.assertEqual(exp_ready["state"], "experimental_ready")
        self.assertTrue(exp_ready["passed"])

        strict_no_gain = fps_plan_workflow.classify_admission(
            {"ok": True, "admissible": True, "gain": False}, experimental=False
        )
        self.assertEqual(strict_no_gain["state"], "research_only")
        self.assertFalse(strict_no_gain["passed"])

        inadmissible_even_experimental = fps_plan_workflow.classify_admission(
            {"ok": True, "admissible": False, "gain": False}, experimental=True
        )
        self.assertEqual(inadmissible_even_experimental["state"], "blocked")
        self.assertFalse(inadmissible_even_experimental["passed"])

    def test_publication_policy_issue_blocks_inadmissible_and_uncorroborated_caution(self):
        self.assertIsNotNone(
            fps_plan_workflow.publication_policy_issue(
                {"caution": False, "corroborated": False},
                {"admissible": False, "gain": True},
            )
        )
        self.assertIsNotNone(
            fps_plan_workflow.publication_policy_issue(
                {"caution": True, "corroborated": False},
                {"admissible": True, "gain": True},
            )
        )
        self.assertIsNotNone(
            fps_plan_workflow.publication_policy_issue(
                {"caution": True, "corroborated": True},
                {"admissible": True, "gain": False},
            )
        )
        self.assertIsNone(
            fps_plan_workflow.publication_policy_issue(
                {"caution": True, "corroborated": True},
                {"admissible": True, "gain": True},
            )
        )


class ResearchRetainedLifecycleTests(unittest.TestCase):
    def test_research_retained_is_retryable_while_untried_levers_and_budget_remain(self):
        rows = [{"lever": "t_departure_delay_ticks", "fields": ["t_departure_delay_ticks"],
                 "value": 30, "accepted": True}]
        choices = {"t_departure_delay_ticks": (0, 30, 60, 90), "default_site": ("A", "B")}
        budget = fps_plan_lifecycle.budget_status(rows)
        wait = fps_plan_lifecycle.wait_state(
            "research_retained", {"reason": "Local trial retained."},
            budget=budget, choices=choices, rows=rows,
        )
        self.assertEqual(wait["state"], "research_retained")
        self.assertEqual(wait["retry"], "new_hypothesis")
        self.assertTrue(wait["another_hypothesis"])
        self.assertEqual(wait["available_fields"], ["default_site"])

        plan = {"decision": "research_retained", "context": "ctx",
                "hosted_context": {"research_status": wait}}
        self.assertTrue(fps_plan_lifecycle.retryable_deferral(plan))
        self.assertFalse(fps_plan_workflow.should_defer(plan, "ctx"))

        exhausted_wait = fps_plan_lifecycle.wait_state(
            "research_retained", {"reason": "Local trial retained."},
            budget=budget, choices={"t_departure_delay_ticks": (0, 30)}, rows=rows,
        )
        self.assertFalse(exhausted_wait["another_hypothesis"])
        exhausted_plan = {"decision": "research_retained", "context": "ctx",
                          "hosted_context": {"research_status": exhausted_wait}}
        self.assertFalse(fps_plan_lifecycle.retryable_deferral(exhausted_plan))
        self.assertTrue(fps_plan_workflow.should_defer(exhausted_plan, "ctx"))


class TokenAccountingAndPromptTests(unittest.TestCase):
    def test_record_attempt_tracks_omitted_mixed_and_explicit_caps(self):
        meter = {"calls": 0, "prompt_bytes": 0, "input_tokens": 0, "max_tokens": None,
                 "seconds": 0.0, "retry_tokens": 0, "attempts": []}
        fps_plan_workflow._record_attempt(
            meter, {"stage": "normal", "max_tokens": None, "prompt_bytes": 100, "seconds": 0.5}
        )
        self.assertIsNone(meter["max_tokens"])
        self.assertEqual(meter["max_tokens_policy"], "provider_default")
        self.assertEqual(meter["max_tokens_omitted"], 1)

        fps_plan_workflow._record_attempt(
            meter, {"stage": "reduced_contract", "max_tokens": 3000, "prompt_bytes": 120, "seconds": 0.4}
        )
        self.assertEqual(meter["max_tokens"], 3000)
        self.assertEqual(meter["max_tokens_policy"], "mixed")
        self.assertEqual(meter["max_tokens_omitted"], 1)

    def test_schema4_prompt_explicitly_states_l1_and_l2_shapes(self):
        plan = {"tactical_schema": 4, "map_profiles": {"dust2-cs2-v54": {"default_site": "A"}}}
        msgs = prompts.fps_plan_messages(plan, {"default_site": ("A", "B")}, {}, [], {})
        system = msgs[0]["content"]
        self.assertIn("L1 single-field change", system)
        self.assertIn("L2 coordinated pair", system)
        self.assertIn("default_site", system)
        self.assertIn("ct_departure_delay_ticks", system)

    def test_release_key_includes_metrics_lifecycle_and_policy_version(self):
        source = inspect.getsource(fps_plan_workflow.release_key)
        self.assertIn("fps_plan_metrics.py", source)
        self.assertIn("fps_plan_lifecycle.py", source)
        self.assertIn("POLICY_VERSION", source)


class RetakeQualificationValidationTests(unittest.TestCase):
    def test_retake_release_qualification_accepts_complete_report_and_rejects_gaps(self):
        bundle_sha = "a" * 64
        valid = _valid_retake_report(bundle_sha)
        self.assertTrue(fps_plan._retake_release_qualification(valid, bundle_sha))

        missing_check = copy.deepcopy(valid)
        del missing_check["checks"]["tight_defuses"]
        self.assertFalse(fps_plan._retake_release_qualification(missing_check, bundle_sha))

        zero_cpu = copy.deepcopy(valid)
        zero_cpu["replay_runtime"][0]["seat_cpu_ms"] = 0
        self.assertFalse(fps_plan._retake_release_qualification(zero_cpu, bundle_sha))

        has_violation = copy.deepcopy(valid)
        has_violation["replay_runtime"][0]["violations"] = ["callback_cpu_limit"]
        self.assertFalse(fps_plan._retake_release_qualification(has_violation, bundle_sha))

        failed_pytest = copy.deepcopy(valid)
        failed_pytest["python"]["failures"] = "1"
        self.assertFalse(fps_plan._retake_release_qualification(failed_pytest, bundle_sha))


class LegacyFPSDraftUploadSkipTests(unittest.TestCase):
    def test_scheduled_upload_skips_obsolete_pre_plan_fps_draft(self):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from coach import loop, sessions, upload_control

        now = datetime.now(timezone.utc)
        session = sessions.new({"start_at": (now + timedelta(minutes=11)).isoformat()}, now)
        legacy_draft = {
            "id": "legacy-draft-id",
            "strategy": {"name": "stationary-travel-threshold"},
            "ready": True,
        }
        state = {
            "phase": "play_B",
            "A": {"last": {}},
            "B": {"last": {}},
            "draft": legacy_draft,
            "session": session,
        }
        upload_mock = Mock(side_effect=AssertionError("upload_draft must not run for legacy FPS drafts"))
        with patch.object(upload_control, "read", return_value={"paused": False, "generation": 1}), \
                patch.object(loop, "save_state", Mock()), \
                patch.object(loop, "refresh_match_evidence", Mock()), \
                patch.object(loop.fps_evaluation, "corpus", return_value=[]), \
                patch.object(loop.improvement_queue, "mark", Mock()), \
                patch.object(loop, "upload_draft", upload_mock):
            message = loop.session_step(SimpleNamespace(), "fps", state, None)
        upload_mock.assert_not_called()
        self.assertEqual(state["session"]["status"], "no_candidate")
        self.assertIn("no new validated FPS plan draft", message)

    def test_settling_preflights_plans_and_authorized_revisions_only(self):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from coach import loop, sessions, upload_control

        cases = (
            ("legacy", {}, False),
            ("unauthorized_revision", {"author": "codex",
                                       "harness_revision": {"user_authorized": False}}, False),
            ("plan", {"validation_stage": fps_plan_workflow.STAGE}, True),
            ("authorized_revision", {"author": "codex",
                                     "harness_revision": {"user_authorized": True}}, True),
        )
        for name, metadata, eligible in cases:
            with self.subTest(draft=name):
                now = datetime.now(timezone.utc)
                session = sessions.new(
                    {"start_at": (now + timedelta(minutes=12, seconds=30)).isoformat()}, now)
                draft = {"id": name, "strategy": {"name": name}, "ready": True, **metadata}
                state = {"phase": "play_B", "A": {"last": {}}, "B": {"last": {}},
                         "draft": draft, "session": session}
                preflight = Mock(return_value=(None, "PASS synthetic preflight"))
                with patch.object(upload_control, "read", return_value={"paused": False, "generation": 1}), \
                        patch.object(loop, "save_state"), \
                        patch.object(loop, "load_state", return_value={}), \
                        patch.object(loop, "refresh_match_evidence"), \
                        patch.object(loop.fps_evaluation, "corpus", return_value=[]), \
                        patch.object(loop, "validate_release", preflight), \
                        patch.object(loop, "upload_draft") as upload:
                    loop.session_step(SimpleNamespace(), "fps", state, None)
                upload.assert_not_called()
                self.assertEqual(session["status"], "settling")
                if eligible:
                    preflight.assert_called_once_with("fps", state, draft["id"])
                    self.assertEqual(session["settling_preflight_draft"], draft["id"])
                else:
                    preflight.assert_not_called()
                    self.assertNotIn("settling_preflight_draft", session)


if __name__ == "__main__":
    unittest.main()

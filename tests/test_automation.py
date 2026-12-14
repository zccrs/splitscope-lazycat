#!/usr/bin/env python3
"""Unit tests for the upstream-tracking / health state machine.

Required coverage (task spec):
  1. same upstream version -> no duplicate build
  2. new upstream version -> build triggered
  3. build failure -> success marker NOT advanced + health alert
  4. upstream API failure -> NOT reported as 'no new release'
  5. Release OK but store submission failed -> the two markers stay split
  6. health issues are deduped (update, not spam)
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import automation as A

NOW = "2026-12-14T00:00:00Z"
NOW_TS = 1797206400.0  # 2026-12-14T00:00:00Z


def fresh_state():
    return {
        "last_seen_upstream": None,
        "last_successful_build": None,
        "last_successful_submission": None,
        "last_check_ok": None,
        "last_check_result": None,
    }


def healthy_runs():
    return {
        A.CHECK_WORKFLOW: {"latest_conclusion": "success", "last_success_at": NOW},
        A.BUILD_WORKFLOW: {"latest_conclusion": "success", "last_success_at": NOW},
    }


class VersionLogic(unittest.TestCase):
    def test_prerelease_ordering(self):
        self.assertTrue(A.is_newer("1.0.0-rc.5", "1.0.0-beta12"))
        self.assertTrue(A.is_newer("1.0.0", "1.0.0-rc.5"))
        self.assertFalse(A.is_newer("1.0.0-beta12", "1.0.0-rc.5"))

    def test_lzc_revision_stripped_for_upstream_compare(self):
        self.assertEqual(A.parse_version("v0.8.9-lzc.3"), A.parse_version("v0.8.9"))
        self.assertFalse(A.is_newer("v0.8.9", "v0.8.9-lzc.2"))

    def test_same_version_no_duplicate_build(self):
        s = fresh_state()
        A.apply_check_result(s, True, "v0.8.9", NOW)
        A.apply_build_result(s, True, "v0.8.9", "v0.8.9-lzc.1", NOW)
        A.apply_check_result(s, True, "v0.8.9", NOW)
        self.assertEqual(s["last_check_result"], "no-new-release")
        self.assertFalse(A.should_build(s))

    def test_new_version_triggers_build(self):
        s = fresh_state()
        A.apply_check_result(s, True, "v0.8.9", NOW)
        A.apply_build_result(s, True, "v0.8.9", "v0.8.9-lzc.1", NOW)
        A.apply_check_result(s, True, "v0.9.0", NOW)
        self.assertEqual(s["last_check_result"], "new-release")
        self.assertTrue(A.should_build(s))

    def test_revision_increments_only_after_release(self):
        self.assertEqual(A.next_revision([], "0.8.9"), 1)
        self.assertEqual(A.next_revision(["v0.8.9-lzc.1"], "0.8.9"), 2)
        # failed attempt created no release -> retry keeps revision 1
        self.assertEqual(A.next_revision(["v0.8.8-lzc.4"], "0.8.9"), 1)


class FailureSemantics(unittest.TestCase):
    def test_build_failure_does_not_advance_and_alerts(self):
        s = fresh_state()
        A.apply_check_result(s, True, "v0.8.9", NOW)
        A.apply_build_result(s, False, "v0.8.9", None, NOW)
        self.assertIsNone(s["last_successful_build"])
        self.assertTrue(A.should_build(s))
        runs = healthy_runs()
        runs[A.BUILD_WORKFLOW]["latest_conclusion"] = "failure"
        # seen just now -> within build grace, but the failed run itself alerts
        alerts = A.evaluate_health(s, runs, NOW_TS, store_enabled=True)
        self.assertTrue(any("failure" in a for a in alerts))

    def test_stale_seen_without_build_alerts(self):
        s = fresh_state()
        A.apply_check_result(s, True, "v0.8.9", NOW)
        old = NOW_TS + 4 * 3600  # 4h later, build never completed
        alerts = A.evaluate_health(s, healthy_runs(), old, store_enabled=True)
        self.assertTrue(any("build not completed" in a for a in alerts))

    def test_api_failure_is_not_no_new_release(self):
        s = fresh_state()
        A.apply_check_result(s, False, None, NOW)
        self.assertEqual(s["last_check_result"], "error")
        self.assertNotEqual(s["last_check_result"], "no-new-release")
        self.assertFalse(s["last_check_ok"])
        alerts = A.evaluate_health(s, healthy_runs(), NOW_TS)
        self.assertTrue(any("FAILED" in a for a in alerts))

    def test_stale_schedule_alerts(self):
        s = fresh_state()
        runs = healthy_runs()
        runs[A.CHECK_WORKFLOW]["last_success_at"] = "2026-12-13T10:00:00Z"  # 14h ago
        alerts = A.evaluate_health(s, runs, NOW_TS)
        self.assertTrue(any(">8h" in a for a in alerts))

    def test_cancelled_and_timed_out_alert(self):
        for concl in ("cancelled", "timed_out"):
            runs = healthy_runs()
            runs[A.BUILD_WORKFLOW]["latest_conclusion"] = concl
            alerts = A.evaluate_health(fresh_state(), runs, NOW_TS)
            self.assertTrue(any(concl in a for a in alerts))

    def test_actions_api_failure_raises_not_silent(self):
        with self.assertRaises(RuntimeError):
            A.evaluate_health(fresh_state(), None, NOW_TS)


class StoreSplitState(unittest.TestCase):
    def test_release_ok_store_fail_keeps_markers_split(self):
        s = fresh_state()
        A.apply_check_result(s, True, "v0.8.9", NOW)
        A.apply_build_result(s, True, "v0.8.9", "v0.8.9-lzc.1", NOW)
        A.apply_submission_result(s, False, "v0.8.9", None, NOW)
        self.assertEqual(s["last_successful_build"], "v0.8.9")
        self.assertIsNone(s["last_successful_submission"])
        self.assertFalse(A.should_build(s))  # build itself succeeded; no rebuild loop
        later = NOW_TS + 4 * 3600
        alerts = A.evaluate_health(s, healthy_runs(), later, store_enabled=True)
        self.assertTrue(any("store submission" in a for a in alerts))

    def test_store_success_clears_alert(self):
        s = fresh_state()
        A.apply_check_result(s, True, "v0.8.9", NOW)
        A.apply_build_result(s, True, "v0.8.9", "v0.8.9-lzc.1", NOW)
        A.apply_submission_result(s, True, "v0.8.9", 25300, NOW)
        alerts = A.evaluate_health(s, healthy_runs(), NOW_TS + 4 * 3600, store_enabled=True)
        self.assertEqual(alerts, [])

    def test_store_disabled_repo_never_alerts_on_submission(self):
        s = fresh_state()
        A.apply_check_result(s, True, "abc123", NOW)
        A.apply_build_result(s, True, "abc123", "v0.2.5-lzc.1", NOW)
        alerts = A.evaluate_health(s, healthy_runs(), NOW_TS + 4 * 3600, store_enabled=False)
        self.assertEqual(alerts, [])


class IssueDedupe(unittest.TestCase):
    def test_update_when_open_issue_exists(self):
        self.assertEqual(A.pick_issue_action([{"number": 7}]), "update")

    def test_create_when_none(self):
        self.assertEqual(A.pick_issue_action([]), "create")


if __name__ == "__main__":
    unittest.main(verbosity=2)
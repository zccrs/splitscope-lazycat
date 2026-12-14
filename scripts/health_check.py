#!/usr/bin/env python3
"""Independent Action-health monitor.

Reads state.json + GitHub Actions API, evaluates health, and on problems
opens/updates ONE issue (label automation-health) and leaves a visible status
block on the latest Release page. An Actions API failure fails this script
(exit 2) — it is never interpreted as 'upstream has no new release'.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import automation as A


def main():
    cfg = A.load_cfg()
    repo = os.environ.get("GITHUB_REPOSITORY") or cfg["github_repo"]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    state = A.load_state(os.path.join(root, "state.json"))
    runs = A.workflow_runs_summary(repo, [A.CHECK_WORKFLOW, A.BUILD_WORKFLOW])
    if runs is None:
        print("ERROR: GitHub Actions API unavailable; health unknown (not 'no new release')", file=sys.stderr)
        return 2
    alerts = A.evaluate_health(state, runs, time.time(), store_enabled=cfg.get("store_submission", False))
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    if alerts:
        body = (
            f"repo: {repo}\nstate: seen={state.get('last_seen_upstream')} "
            f"built={state.get('last_successful_build')} submitted={state.get('last_successful_submission')}\n"
            f"runs: {runs}"
        )
        num, act = A.ensure_health_issue(repo, f"[automation] {cfg['app']} pipeline unhealthy", body, alerts)
        md = f"⚠️ **自动化状态（{stamp}）**：流水线异常，详见 issue #{num}。\n" + "\n".join(f"- {a}" for a in alerts)
        A.set_release_status(repo, md)
        print(f"ALERT issue #{num} {act}:")
        for a in alerts:
            print(" -", a)
        return 0  # alerting succeeded; issue carries the signal
    A.close_health_issues(repo, f"✅ {stamp} 流水线恢复正常，自动关闭。")
    md = f"✅ **自动化状态（{stamp}）**：上游巡检与构建流水线正常。seen={state.get('last_seen_upstream')} built={state.get('last_successful_build')}"
    if cfg.get("store_submission"):
        md += f" submitted={state.get('last_successful_submission')} (review {state.get('last_submission_review_id')})"
    A.set_release_status(repo, md)
    print("healthy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
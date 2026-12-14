#!/usr/bin/env python3
"""Shared automation logic for LazyCat packaging repos.

Pure state-machine / health functions live here so they can be unit-tested
without network access. Network helpers (GitHub API) are thin wrappers.

Hard rules encoded here:
  * An upstream API failure is NEVER reported as "no new release".
  * A failed build/test/release/submission never advances the corresponding
    success marker, so the next scheduled run retries.
  * "seen upstream", "successfully built" and "successfully submitted to the
    store" are three independent markers.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

GITHUB_API = "https://api.github.com"
HEALTH_LABEL = "automation-health"
CHECK_WORKFLOW = "upstream-check.yml"
BUILD_WORKFLOW = "build-release.yml"
STALE_CHECK_HOURS = 8      # scheduled every 6h; >8h without success = alert
BUILD_GRACE_HOURS = 3      # give a dispatched build time to finish before alerting
BAD_CONCLUSIONS = {"failure", "cancelled", "timed_out", "startup_failure", "action_required"}


# ---------------------------------------------------------------- versioning
PRE_RANK = {"alpha": 1, "a": 1, "beta": 2, "b": 2, "rc": 3, "pre": 3}


def parse_version(tag):
    """'v0.8.9' / '0.8.9-lzc.2' / '1.0.0-rc.5' -> sortable tuple.

    Pre-release type ranks below stable; the LazyCat revision (-lzc.N) is
    stripped for upstream comparison and handled separately.
    """
    s = str(tag).lstrip("vV")
    s = re.sub(r"-lzc\.\d+$", "", s)
    m = re.match(r"^(\d+(?:\.\d+)*)(?:[-.]([A-Za-z]+)[.-]?(\d+)?)?$", s)
    if not m:
        raise ValueError(f"unparseable version: {tag!r}")
    nums = tuple(int(x) for x in m.group(1).split("."))
    nums = nums + (0,) * (3 - len(nums)) if len(nums) < 3 else nums
    if m.group(2):
        rank = PRE_RANK.get(m.group(2).lower(), 0)
        return nums + (rank, int(m.group(3) or 0))
    return nums + (9, 0)


def is_newer(candidate, baseline):
    if not baseline:
        return True
    return parse_version(candidate) > parse_version(baseline)


def next_revision(existing_tags, upstream_version):
    """Revision = count of existing releases for this upstream version + 1.

    A failed attempt creates no release, so retries reuse the same revision.
    """
    base = str(upstream_version).lstrip("vV")
    prefix = f"v{base}-lzc."
    n = 0
    for t in existing_tags:
        if t.startswith(prefix):
            m = re.match(re.escape(prefix) + r"(\d+)$", t)
            if m:
                n = max(n, int(m.group(1)))
    return n + 1


# ---------------------------------------------------------------- state machine
def load_state(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def apply_check_result(state, api_ok, upstream, now_iso):
    """Record the outcome of one upstream poll.

    api_ok=False -> result 'error', markers untouched. Only a successful API
    call plus a completed comparison may yield 'no-new-release'.
    """
    state["last_check_at"] = now_iso
    state["last_check_ok"] = bool(api_ok)
    if not api_ok:
        state["last_check_result"] = "error"
        return state
    state["last_check_result"] = (
        "new-release" if upstream != state.get("last_seen_upstream") else "no-new-release"
    )
    if upstream != state.get("last_seen_upstream"):
        state["last_seen_upstream"] = upstream
        state["last_seen_at"] = now_iso
    return state


def should_build(state):
    return bool(state.get("last_seen_upstream")) and (
        state.get("last_seen_upstream") != state.get("last_successful_build")
    )


def apply_build_result(state, ok, upstream, release_tag, now_iso):
    if ok:
        state["last_successful_build"] = upstream
        state["last_build_tag"] = release_tag
        state["last_built_at"] = now_iso
    return state


def apply_submission_result(state, ok, upstream, review_id, now_iso):
    if ok:
        state["last_successful_submission"] = upstream
        state["last_submission_review_id"] = review_id
        state["last_submitted_at"] = now_iso
    return state


# ---------------------------------------------------------------- health
def _hours_since(iso, now_ts):
    if not iso:
        return float("inf")
    import datetime

    t = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    return (now_ts - t) / 3600.0


def evaluate_health(state, runs, now_ts, store_enabled=True):
    """runs: {workflow_filename: {'latest_conclusion': str|None,
                                  'last_success_at': iso|None}}
    Returns a list of alert strings (empty = healthy).
    `runs=None` means the Actions API itself failed -> caller must fail the
    run, never interpret it as 'nothing new upstream'.
    """
    if runs is None:
        raise RuntimeError("actions API unavailable; cannot evaluate health")
    alerts = []
    for wf in (CHECK_WORKFLOW, BUILD_WORKFLOW):
        r = runs.get(wf)
        if not r or r.get("latest_conclusion") is None:
            alerts.append(f"{wf}: no completed run found (never ran or API gap)")
        elif r["latest_conclusion"] in BAD_CONCLUSIONS:
            alerts.append(f"{wf}: latest run conclusion = {r['latest_conclusion']}")
    chk = runs.get(CHECK_WORKFLOW) or {}
    if _hours_since(chk.get("last_success_at"), now_ts) > STALE_CHECK_HOURS:
        alerts.append(
            f"upstream check has not succeeded for >{STALE_CHECK_HOURS}h "
            "(schedule stalled or keeps failing)"
        )
    if state.get("last_check_ok") is False:
        alerts.append("last upstream API call FAILED (this is NOT 'no new release')")
    if should_build(state):
        seen_h = _hours_since(state.get("last_seen_at"), now_ts)
        if seen_h > BUILD_GRACE_HOURS:
            alerts.append(
                f"upstream {state.get('last_seen_upstream')} seen {seen_h:.1f}h ago "
                f"but build not completed (last built: {state.get('last_successful_build')})"
            )
    if store_enabled and state.get("last_successful_build") and (
        state.get("last_successful_build") != state.get("last_successful_submission")
    ):
        built_h = _hours_since(state.get("last_built_at"), now_ts)
        if built_h > BUILD_GRACE_HOURS:
            alerts.append(
                f"build {state.get('last_build_tag')} released but store submission "
                "not completed (missing secret / copy-image / review failure?)"
            )
    return alerts


def pick_issue_action(open_issues_with_label):
    """Dedupe: update the existing open health issue instead of opening more."""
    return "update" if open_issues_with_label else "create"


# ---------------------------------------------------------------- GitHub API
def gh_token():
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""


def gh_request(method, path, payload=None, token=None, timeout=60):
    url = path if path.startswith("http") else GITHUB_API + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "lazycat-packaging-automation")
    tok = token or gh_token()
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode()
        return json.loads(body) if body else None


def latest_upstream(cfg):
    """Return (ok, version_or_sha). ok=False means the API call failed."""
    repo = cfg["upstream_repo"]
    try:
        if cfg["upstream_mode"] == "releases":
            d = gh_request("GET", f"/repos/{repo}/releases/latest")
            if d.get("draft") or d.get("prerelease"):
                # releases/latest should already exclude them; be explicit.
                return False, None
            return True, d["tag_name"]
        else:
            branch = cfg.get("upstream_branch", "main")
            d = gh_request("GET", f"/repos/{repo}/commits/{branch}")
            return True, d["sha"]
    except (urllib.error.URLError, urllib.error.HTTPError, KeyError, ValueError, TimeoutError):
        return False, None


def workflow_runs_summary(repo, filenames):
    """Latest conclusion + most recent success time per workflow. None on API failure."""
    try:
        wfs = gh_request("GET", f"/repos/{repo}/actions/workflows")
        by_file = {w["path"].split("/")[-1]: w["id"] for w in wfs.get("workflows", [])}
        out = {}
        import datetime

        for fn in filenames:
            wid = by_file.get(fn)
            if wid is None:
                out[fn] = {"latest_conclusion": None, "last_success_at": None}
                continue
            runs = gh_request(
                "GET", f"/repos/{repo}/actions/workflows/{wid}/runs?per_page=30"
            ).get("workflow_runs", [])
            completed = [r for r in runs if r.get("status") == "completed"]
            latest = completed[0]["conclusion"] if completed else None
            succ = next((r for r in completed if r["conclusion"] == "success"), None)
            out[fn] = {
                "latest_conclusion": latest,
                "last_success_at": succ["updated_at"] if succ else None,
            }
        return out
    except (urllib.error.URLError, urllib.error.HTTPError, KeyError, ValueError, TimeoutError):
        return None


def ensure_health_issue(repo, title, body, alerts):
    """Create or update a single open issue labelled automation-health."""
    existing = gh_request(
        "GET", f"/repos/{repo}/issues?labels={HEALTH_LABEL}&state=open&per_page=10"
    )
    action = pick_issue_action(existing)
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    section = f"### {stamp}\n" + "\n".join(f"- {a}" for a in alerts)
    if action == "update":
        issue = existing[0]
        gh_request(
            "POST", f"/repos/{repo}/issues/{issue['number']}/comments", {"body": section}
        )
        return issue["number"], "updated"
    issue = gh_request(
        "POST",
        f"/repos/{repo}/issues",
        {"title": title, "body": section + "\n\n" + body, "labels": [HEALTH_LABEL]},
    )
    return issue["number"], "created"


def close_health_issues(repo, note):
    existing = gh_request(
        "GET", f"/repos/{repo}/issues?labels={HEALTH_LABEL}&state=open&per_page=10"
    )
    for issue in existing:
        gh_request(
            "POST", f"/repos/{repo}/issues/{issue['number']}/comments", {"body": note}
        )
        gh_request("PATCH", f"/repos/{repo}/issues/{issue['number']}", {"state": "closed"})


def set_release_status(repo, status_md):
    """Leave a visible automation-status block on the latest Release page."""
    try:
        rel = gh_request("GET", f"/repos/{repo}/releases/latest")
    except urllib.error.HTTPError:
        return None
    body = rel.get("body") or ""
    start, end = "<!-- automation-status -->", "<!-- /automation-status -->"
    block = f"{start}\n{status_md}\n{end}"
    if start in body and end in body:
        body = body[: body.index(start)] + block + body[body.index(end) + len(end):]
    else:
        body = body.rstrip() + "\n\n" + block
    gh_request("PATCH", f"/repos/{repo}/releases/{rel['id']}", {"body": body})
    return rel.get("html_url")


def load_cfg():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "app_config.json"), encoding="utf-8") as f:
        return json.load(f)


def now_iso():
    import datetime

    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


if __name__ == "__main__":
    # small CLI: open-issue / close-issues (used by merge-conflict path)
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    cfg = load_cfg()
    repo = os.environ.get("GITHUB_REPOSITORY") or cfg["github_repo"]
    if cmd == "open-issue":
        title, body = sys.argv[2], sys.argv[3]
        n, act = ensure_health_issue(repo, title, body, [title])
        print(f"issue #{n} {act}")
    elif cmd == "close-issues":
        close_health_issues(repo, sys.argv[2] if len(sys.argv) > 2 else "recovered")
        print("closed")
    else:
        print("usage: automation.py open-issue <title> <body> | close-issues [note]")
        sys.exit(2)
#!/usr/bin/env python3
"""Poll upstream; update state.json; emit GitHub Actions outputs.

Exit codes: 0 = check completed (new or same version), 1 = upstream API
failure (state records 'error'; NEVER 'no-new-release').
Outputs (GITHUB_OUTPUT): result=new-release|no-new-release|error,
upstream=<tag-or-sha>, should_build=true|false.
The workflow commits state.json afterwards and dispatches the build when
should_build=true.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import automation as A


def main():
    cfg = A.load_cfg()
    state_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state.json")
    state = A.load_state(state_path)
    ok, upstream = A.latest_upstream(cfg)
    state = A.apply_check_result(state, ok, upstream, A.now_iso())
    A.save_state(state_path, state)
    result = state["last_check_result"]
    build = A.should_build(state)
    out = os.environ.get("GITHUB_OUTPUT")
    lines = [f"result={result}", f"upstream={upstream or ''}", f"should_build={'true' if build else 'false'}"]
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    if not ok:
        print("ERROR: upstream API call failed; this is NOT 'no new release'", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
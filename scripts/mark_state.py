#!/usr/bin/env python3
"""Mark build / submission success in state.json (failure never advances)."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import automation as A

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=["build", "submission"])
    p.add_argument("--ok", required=True, choices=["true", "false"])
    p.add_argument("--upstream", required=True)
    p.add_argument("--tag", default=None)
    p.add_argument("--review-id", type=int, default=None)
    a = p.parse_args()
    path = os.path.join(ROOT, "state.json")
    s = A.load_state(path)
    ok = a.ok == "true"
    if a.kind == "build":
        A.apply_build_result(s, ok, a.upstream, a.tag, A.now_iso())
    else:
        A.apply_submission_result(s, ok, a.upstream, a.review_id, A.now_iso())
    A.save_state(path, s)
    print(f"{a.kind} ok={ok} upstream={a.upstream}")


if __name__ == "__main__":
    main()
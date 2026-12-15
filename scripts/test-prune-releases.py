#!/usr/bin/env python3
"""scripts/prune-releases.py: which releases the plan keeps and which it deletes.

Usage: python3 -I scripts/test-prune-releases.py
"""
import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("prune", os.path.join(HERE, "prune-releases.py"))
prune = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prune)

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
BASE = "https://github.com/o/r/releases/download"


def rel(n, days_ago, **kw):
    return {"tag": f"community-{n}", "published": NOW - timedelta(days=days_ago), "draft": False, "prerelease": False, **kw}


def cat(*tags, beta=None):
    apps = [{"file": f"a{i}.wgt", "download_url": f"{BASE}/{t}/a{i}.wgt"} for i, t in enumerate(tags)]
    if beta:
        apps[0]["beta"] = {"download_url": f"{BASE}/{beta}/a0.wgt.beta"}
    return {"apps": apps}


def check(name, got, want):
    if got != want:
        print(f"FAIL {name}: got {got}, want {want}")
        sys.exit(1)
    print(f"ok   {name}")


releases = [rel(1, 200), rel(2, 150), rel(3, 100), rel(4, 40), rel(5, 20), rel(6, 1),
            {"tag": "v1.0", "published": NOW - timedelta(days=300), "draft": False, "prerelease": False},
            rel(7, 90, draft=True)]
catalogs = {
    "community-6": cat("community-6", "community-5"),
    # Current when the 30 days began: still points into 2, and into 1 for a beta.
    "community-4": cat("community-4", "community-2", beta="community-1"),
}
keep, delete = prune.plan(releases, catalogs.get, NOW, 30)
check("keeps the recent ones and what the catalog at the start of the period points into",
      keep, ["community-1", "community-2", "community-4", "community-5", "community-6"])
check("deletes only the old release nothing points into", delete, ["community-3"])

try:
    prune.plan(releases, {"community-6": catalogs["community-6"]}.get, NOW, 30)
    check("an unreadable catalog stops the run", "no error", "LookupError")
except LookupError:
    print("ok   an unreadable catalog stops the run")

keep, delete = prune.plan([rel(1, 5), rel(2, 1)], {"community-2": cat("community-2")}.get, NOW, 30)
check("nothing is old enough", delete, [])
check("no releases at all", prune.plan([], {}.get, NOW, 30), ([], []))

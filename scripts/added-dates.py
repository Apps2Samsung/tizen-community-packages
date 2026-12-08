#!/usr/bin/env python3
"""When each shipped file's app joined the catalog: {"<output_name>": "YYYY-MM-DD"} on stdout.

The date is the day (UTC) the package's manifest landed in packages/ on this branch, read from
git: build-catalog.sh puts it on the file's entry as "added" (docs/catalog.md), so a client can
show the newest apps. Nobody has to write it down, and it is right for every app already there.

- A renamed manifest keeps its date, and so does one that was deleted and added again.
- Every file of a manifest gets the manifest's date: a new variant of an old app is not new.
- Merges count on the day they landed (--first-parent), not on the day of the commits in them.

Prints {} when the history is not there (not a git checkout, or a shallow one, where the oldest
commit would pass for the day everything was added): a missing date is better than a wrong one.

Usage: python3 -I scripts/added-dates.py [packages-dir]
"""
import json
import os
import subprocess
import sys


def git(pkg_dir, *args):
    env = dict(os.environ, TZ="UTC", LC_ALL="C")
    return subprocess.run(["git", "-C", pkg_dir, "-c", "core.quotePath=false"] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, check=True).stdout.decode("utf-8", "replace")


def manifest_dates(pkg_dir):
    """{manifest file name: date}, or None when git cannot tell."""
    try:
        if git(pkg_dir, "rev-parse", "--is-shallow-repository").strip() != "false":
            return None
        log = git(pkg_dir, "log", "--first-parent", "--reverse", "--relative", "-M", "--diff-filter=AR",
                  "--name-status", "--date=format-local:%Y-%m-%d", "--format=@%cd", "--", ".")
    except (OSError, subprocess.CalledProcessError):
        return None
    dates, day = {}, None
    for line in log.splitlines():
        if line.startswith("@"):
            day = line[1:]
            continue
        parts = line.split("\t")
        if day is None or len(parts) < 2:
            continue
        if parts[0] == "A":
            dates.setdefault(parts[1], day)
        elif parts[0].startswith("R") and len(parts) == 3:
            dates.setdefault(parts[2], dates.get(parts[1], day))
    return dates


def main():
    pkg_dir = sys.argv[1] if len(sys.argv) > 1 else "packages"
    dates = manifest_dates(pkg_dir)
    out = {}
    if dates is None:
        print("added-dates: no full git history for %s, catalog entries get no \"added\"" % pkg_dir, file=sys.stderr)
    else:
        for name in sorted(os.listdir(pkg_dir)):
            day = dates.get(name)
            if not name.endswith(".json") or not day:
                continue
            try:
                with open(os.path.join(pkg_dir, name), encoding="utf-8") as fh:
                    doc = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(doc, dict):
                continue
            assets = doc.get("assets")
            files = [a.get("output_name") for a in assets if isinstance(a, dict)] if isinstance(assets, list) else [doc.get("output_name")]
            for f in files:
                # Two manifests naming one file would be a duplicate elsewhere; here the older date stands.
                if isinstance(f, str) and f and (f not in out or day < out[f]):
                    out[f] = day
    json.dump(out, sys.stdout, indent=0, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""scripts/added-dates.py against a throwaway git repository: the date is the day a manifest
landed, and stays that through a rename, a delete and re-add, and a new variant; a shallow
clone gives no dates at all.

Usage: python3 -I scripts/test-added-dates.py   (needs git)
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "added-dates.py")


def run(cwd, *args, **env):
    e = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, **env)
    return subprocess.run(list(args), cwd=cwd, env=e, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode()


def commit(repo, when, message):
    run(repo, "git", "add", "-A")
    run(repo, "git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", message,
        GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)


def write(repo, name, doc):
    with open(os.path.join(repo, "packages", name), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def dates(repo):
    return json.loads(run(repo, sys.executable, "-I", SCRIPT, "packages"))


def main():
    failed = []

    def check(what, got, want):
        if got != want:
            failed.append("%s: got %r, want %r" % (what, got, want))

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "packages"))
        run(repo, "git", "init", "-q", "-b", "main")

        one = {"name": "One", "description": "First app, long enough to survive rename detection.", "category": "media",
               "repo": "example-owner/one", "source": "release", "output_name": "One.wgt"}
        two = {"name": "Two", "description": "Second app, with two files in one manifest.", "category": "games",
               "repo": "example-owner/two", "source": "release",
               "assets": [{"match": "a", "output_name": "Two.tpk"}]}
        write(repo, "a__one.json", one)
        # 23:30 at UTC-5 is the next day in UTC: the date is the UTC one.
        commit(repo, "2026-01-10T23:30:00-05:00", "add one")
        write(repo, "b__two.json", two)
        commit(repo, "2026-02-01T12:00:00+00:00", "add two")
        check("first dates", dates(repo), {"One.wgt": "2026-01-11", "Two.tpk": "2026-02-01"})

        # A rename with an edit, a new variant, and an unrelated file in packages/.
        run(repo, "git", "mv", "packages/a__one.json", "packages/a__uno.json")
        one["enabled"] = False
        write(repo, "a__uno.json", one)
        two["assets"].append({"match": "b", "output_name": "Two-legacy.tpk"})
        write(repo, "b__two.json", two)
        with open(os.path.join(repo, "packages", "README.md"), "w") as fh:
            fh.write("not a manifest\n")
        commit(repo, "2026-03-01T12:00:00+00:00", "rename, variant")
        check("rename and variant", dates(repo),
              {"One.wgt": "2026-01-11", "Two.tpk": "2026-02-01", "Two-legacy.tpk": "2026-02-01"})

        # Deleted, then added again under the same name: the first date stands.
        os.remove(os.path.join(repo, "packages", "b__two.json"))
        commit(repo, "2026-04-01T12:00:00+00:00", "drop two")
        check("after delete", dates(repo), {"One.wgt": "2026-01-11"})
        write(repo, "b__two.json", two)
        write(repo, "c__three.json", {"name": "Three", "description": "Third.", "category": "tools",
                                      "repo": "example-owner/three", "source": "build", "output_name": "Three.wgt"})
        commit(repo, "2026-05-01T12:00:00+00:00", "two is back, three is new")
        check("re-add", dates(repo), {"One.wgt": "2026-01-11", "Two.tpk": "2026-02-01", "Two-legacy.tpk": "2026-02-01",
                                      "Three.wgt": "2026-05-01"})

        # A shallow clone would date everything on its oldest commit: no dates instead.
        shallow = os.path.join(tmp, "shallow")
        run(tmp, "git", "clone", "-q", "--depth", "1", "file://" + repo, shallow)
        check("shallow clone", dates(shallow), {})

        # Not a git checkout at all.
        plain = os.path.join(tmp, "plain")
        os.makedirs(os.path.join(plain, "packages"))
        write(plain, "a__one.json", one)
        check("no git", dates(plain), {})

    for f in failed:
        print("FAIL " + f)
    if failed:
        sys.exit(1)
    print("added-dates: ok")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Remove community-<N> releases that no recent catalog points into.

A bundle is the set of files its catalog.json lists (docs/catalog.md, Where the files are), and a
file that did not change stays in the older release it was uploaded to. So a release is kept when:

  - it was published in the last KEEP_DAYS days, or
  - a catalog.json from that period has a download_url into it.

A file only ever moves to a newer release, so every older release that any catalog of the period
points into is already named by the catalog that was current when the period began: the catalog of
the newest release published before it. That one file is all that has to be read, besides the
newest catalog as a second opinion.

Everything else is deleted, release and tag, oldest first. Drafts, prereleases and tags that are
not community-<N> are never touched. Nothing is deleted when a needed catalog can't be read.

Usage: GITHUB_TOKEN=... GITHUB_REPOSITORY=owner/repo python3 -I scripts/prune-releases.py [--delete] [--keep-days 30] [--limit 200]
Without --delete it only prints the plan.
"""
import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://api.github.com"
TAG = re.compile(r"^community-(\d+)$")
PAGE = 30
URL_TAG = re.compile(r"/releases/download/([^/]+)/")


def referenced_tags(catalog):
    """Every release tag a catalog's download_url fields point into (files and their betas)."""
    tags = set()
    for app in (catalog or {}).get("apps") or []:
        for entry in (app, app.get("beta") or {}):
            m = URL_TAG.search(entry.get("download_url") or "")
            if m:
                tags.add(m.group(1))
    return tags


def plan(releases, catalog_of, now, keep_days):
    """(keep, delete) lists of tags. catalog_of(tag) returns the parsed catalog.json of a release.

    releases: [{"tag": str, "published": datetime, "draft": bool, "prerelease": bool}]
    Raises LookupError when a catalog the plan depends on can't be read.
    """
    bundles = sorted((r for r in releases if TAG.match(r["tag"]) and not r["draft"] and not r["prerelease"]),
                     key=lambda r: int(TAG.match(r["tag"]).group(1)))
    if not bundles:
        return [], []
    cutoff = now - timedelta(days=keep_days)
    recent = [r for r in bundles if r["published"] >= cutoff]
    older = [r for r in bundles if r["published"] < cutoff]
    keep = {r["tag"] for r in recent}
    readers = [bundles[-1]] + ([older[-1]] if older else [])
    for r in readers:
        catalog = catalog_of(r["tag"])
        if not isinstance(catalog, dict) or not catalog.get("apps"):
            raise LookupError(f"no usable catalog.json in {r['tag']}")
        keep.add(r["tag"])
        keep |= referenced_tags(catalog)
    delete = [r["tag"] for r in older if r["tag"] not in keep]
    return sorted(keep & {r["tag"] for r in bundles}, key=lambda t: int(TAG.match(t).group(1))), delete


def request(method, url, accept="application/vnd.github+json"):
    req = urllib.request.Request(url, method=method, headers={
        "Accept": accept,
        "User-Agent": "tizen-community-packages-prune",
        "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
    })
    # GitHub answers a busy repository with a 502 or 504 now and then: a read is tried again,
    # a delete is not (the caller reports it and goes on).
    tries = 4 if method == "GET" else 1
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == tries - 1:
                raise
        except (urllib.error.URLError, http.client.HTTPException, OSError):
            # Also a body that stops halfway: a page of releases is several megabytes.
            if attempt == tries - 1:
                raise
        time.sleep(5 * (attempt + 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--delete", action="store_true")
    ap.add_argument("--keep-days", type=int, default=30)
    ap.add_argument("--limit", type=int, default=200)
    args = ap.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]

    raw, page = [], 1
    while True:
        # Small pages: every release lists all its assets, so 100 at a time is a 30 MB answer.
        batch = json.loads(request("GET", f"{API}/repos/{repo}/releases?per_page={PAGE}&page={page}"))
        raw += batch
        if len(batch) < PAGE:
            break
        page += 1
    by_tag = {r["tag_name"]: r for r in raw}
    releases = [{
        "tag": r["tag_name"],
        "published": datetime.fromisoformat((r.get("published_at") or r["created_at"]).replace("Z", "+00:00")),
        "draft": bool(r.get("draft")),
        "prerelease": bool(r.get("prerelease")),
    } for r in raw]

    def catalog_of(tag):
        asset = next((a for a in by_tag[tag].get("assets", []) if a["name"] == "catalog.json"), None)
        if not asset:
            return None
        try:
            return json.loads(request("GET", asset["url"], accept="application/octet-stream"))
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
            return None

    try:
        keep, delete = plan(releases, catalog_of, datetime.now(timezone.utc), args.keep_days)
    except LookupError as e:
        print(f"::error::{e}: nothing deleted.")
        return 1
    print(f"{len(raw)} releases: keeping {len(keep)}, {len(delete)} to delete (older than {args.keep_days} days, no recent catalog points into them).")
    if delete:
        print("Oldest: " + delete[0] + ", newest: " + delete[-1])
    if not args.delete:
        print("Dry run: nothing deleted. Run with --delete to remove them.")
        return 0
    done = 0
    for tag in delete[:args.limit]:
        try:
            request("DELETE", f"{API}/repos/{repo}/releases/{by_tag[tag]['id']}")
        except urllib.error.URLError as e:
            print(f"::warning::Could not delete the release {tag}: {e}")
            continue
        try:
            request("DELETE", f"{API}/repos/{repo}/git/refs/tags/{tag}")
        except urllib.error.URLError:
            pass
        done += 1
    print(f"Deleted {done} releases" + (f", {len(delete) - args.limit} left for the next run." if len(delete) > args.limit else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())

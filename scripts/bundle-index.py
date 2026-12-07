#!/usr/bin/env python3
"""Where every file of a community bundle lives, and getting files from there.

catalog.json names, for each file it lists, the release asset that holds it
(download_url, size, sha256; docs/catalog.md). A bundle therefore does not
have to carry every file itself: a file that did not change stays in the
release it was first uploaded to, and the next catalog points at it again.
That is what lets a sync upload only what changed (discussion #362).

  bundle-index.py locate --releases releases.json --out prev/catalog.json
                         [--tag community-123] [--files-out prev-files.json]
                         [--no-verify]
      Takes the newest published community-* release from a saved
      /releases API listing (or the one named by --tag), downloads its
      catalog.json and writes it with every entry located:
        - an entry without download_url (a bundle from before the field
          existed) gets it, with size and sha256, from the release's own
          asset of that name;
        - every download_url is then checked with a HEAD request. One that
          answers 404 loses its location, so the sync rebuilds that package
          instead of publishing a catalog that points at nothing.
      --files-out gets the names of the located files, betas included.
      Prints "tag=<tag>" (empty when there is no community release yet).

  bundle-index.py fetch --catalog prev/catalog.json --dir carried NAME...
  bundle-index.py fetch --catalog prev/catalog.json --dir _scan --all
      Downloads the named files (or all of them) from where the catalog says
      they are and checks size and sha256. Exit 1 when one could not be
      fetched: a short bundle must never be published as if it were whole.

Standard library only. Downloaded files are untrusted data: they are written
to disk and hashed, never opened or executed here.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

USER_AGENT = "tizen-community-packages-sync"
LOCATION = ("download_url", "size", "sha256")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def release_url_prefix(repo):
    return f"https://github.com/{repo}/releases/download/"


def bundle_number(release):
    """N of a release tagged community-N, None for any other release."""
    match = re.fullmatch(r"community-([0-9]+)", str(release.get("tag_name", "")))
    return int(match.group(1)) if match else None


def http_get(url, timeout=60, tries=4):
    """The body of url, retried on anything but a 4xx answer."""
    last = None
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = e
            if 400 <= e.code < 500 and e.code not in (408, 429):
                raise
        except (urllib.error.URLError, OSError) as e:
            last = e
        if attempt < tries:
            time.sleep(attempt * 10)
    raise last


def exists(url):
    """True / False when the server says so, None when it could not be asked.

    A release asset answers a HEAD with a redirect to its storage; that is not
    followed, the redirect itself is the answer.
    """
    opener = urllib.request.build_opener(NoRedirect)
    for attempt in (1, 2, 3):
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
            with opener.open(req, timeout=20):
                return True
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                return True
            if e.code == 404:
                return False
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(attempt * 2)
    return None


def located(entry):
    return bool(entry.get("download_url")) and bool(entry.get("sha256")) and isinstance(entry.get("size"), int)


def entries(catalog):
    """Every file the catalog names: (name, entry, owning app or None for a stable file)."""
    for app in catalog.get("apps") or []:
        if app.get("file"):
            yield app["file"], app, None
        beta = app.get("beta")
        if isinstance(beta, dict) and beta.get("file"):
            yield beta["file"], beta, app


def cmd_locate(args):
    with open(args.releases, encoding="utf-8") as fh:
        releases = json.load(fh)
    if not isinstance(releases, list):
        sys.exit("::error::The release listing is not a list (an API error page?).")
    # Newest first by run number. The order of GitHub's listing is not that:
    # it had community-999 before community-1001 (discussion #362).
    bundles = sorted((r for r in releases if not r.get("draft") and bundle_number(r) is not None),
                     key=bundle_number, reverse=True)
    if args.tag:
        bundles = [r for r in bundles if r.get("tag_name") == args.tag]
        if not bundles:
            sys.exit(f"::error::No published release {args.tag} in the listing.")
    if not bundles:
        print("No published community release yet.", file=sys.stderr)
        print("tag=")
        return 0
    release = bundles[0]
    tag = release["tag_name"]
    assets = {a["name"]: a for a in release.get("assets") or []}

    catalog = {"apps": []}
    if "catalog.json" in assets:
        try:
            catalog = json.loads(http_get(assets["catalog.json"]["browser_download_url"]))
        except Exception as e:  # noqa: BLE001 - any failure here means: do not plan a sync on a guess
            sys.exit(f"::error::Could not read catalog.json of {tag}: {e}")
        if not isinstance(catalog, dict) or not isinstance(catalog.get("apps"), list):
            sys.exit(f"::error::catalog.json of {tag} is not a catalog.")
    else:
        print(f"::warning::{tag} has no catalog.json; nothing can be reused from it.", file=sys.stderr)

    # Bundles from before the location fields: every file is in the release itself.
    stamped = 0
    for name, entry, _ in entries(catalog):
        if located(entry):
            continue
        asset = assets.get(name)
        digest = str((asset or {}).get("digest") or "")
        if asset and asset.get("state", "uploaded") == "uploaded" and digest.startswith("sha256:"):
            entry["download_url"] = asset["browser_download_url"]
            entry["size"] = asset["size"]
            entry.setdefault("sha256", digest[len("sha256:"):])
            stamped += 1

    # Only ever point at this repository's own release assets.
    prefix = release_url_prefix(args.repo)
    lost = []
    for name, entry, _ in entries(catalog):
        if entry.get("download_url") and not str(entry["download_url"]).startswith(prefix):
            lost.append((name, "not a release asset of this repository"))
            entry.pop("download_url")

    unknown = 0
    if not args.no_verify:
        todo = [(name, entry) for name, entry, _ in entries(catalog) if located(entry)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            answers = list(pool.map(lambda t: exists(t[1]["download_url"]), todo))
        for (name, entry), answer in zip(todo, answers):
            if answer is False:
                lost.append((name, "its release asset is gone (404)"))
                entry.pop("download_url")
            elif answer is None:
                unknown += 1

    # An entry that is not located carries no half location; a beta without one is no beta.
    for app in catalog["apps"]:
        if not located(app):
            for key in LOCATION:
                app.pop(key, None)
        beta = app.get("beta")
        if isinstance(beta, dict) and not located(beta):
            app.pop("beta")

    for name, why in lost:
        print(f"::warning title=File not reusable::{name}: {why}. Its package is refreshed in this run.", file=sys.stderr)
    have = sorted(name for name, entry, _ in entries(catalog) if located(entry))
    total = sum(1 for _ in catalog["apps"])
    print(f"{tag}: {len(have)} located file(s) for {total} catalog entr(ies), "
          f"{stamped} located from the release's own assets, {len(lost)} lost"
          + (f", {unknown} not checked (no answer)" if unknown else ""), file=sys.stderr)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(catalog, fh, indent=2)
        fh.write("\n")
    if args.files_out:
        with open(args.files_out, "w", encoding="utf-8") as fh:
            json.dump(have, fh)
    print(f"tag={tag}")
    return 0


def fetch_one(name, entry, directory):
    """None when the file is in directory and matches the catalog, else the reason."""
    dest = os.path.join(directory, name)
    part = dest + ".part"
    last = "no attempt made"
    for attempt in (1, 2, 3, 4):
        try:
            sha = hashlib.sha256()
            size = 0
            req = urllib.request.Request(entry["download_url"], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as resp, open(part, "wb") as out:
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    sha.update(chunk)
                    size += len(chunk)
            if size != entry["size"]:
                last = f"{size} bytes, the catalog says {entry['size']}"
            elif sha.hexdigest() != entry["sha256"]:
                last = "its SHA-256 is not the one in the catalog"
            else:
                os.replace(part, dest)
                return None
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code == 404:
                break
        except (urllib.error.URLError, OSError) as e:
            last = str(e)
        time.sleep(attempt * 10)
    if os.path.exists(part):
        os.remove(part)
    return last


def cmd_fetch(args):
    with open(args.catalog, encoding="utf-8") as fh:
        catalog = json.load(fh)
    index = {name: entry for name, entry, _ in entries(catalog) if located(entry)}
    if args.all:
        names = sorted(index)
    else:
        names = list(dict.fromkeys(args.names))
    os.makedirs(args.dir, exist_ok=True)
    failed = []
    for name in names:
        # A name is only ever a file name inside --dir.
        if name != os.path.basename(name) or name in ("", ".", ".."):
            failed.append((name, "not a plain file name"))
        elif name not in index:
            failed.append((name, "the catalog does not say where it is"))
    todo = [n for n in names if n in index and n == os.path.basename(n)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda n: fetch_one(n, index[n], args.dir), todo))
    for name, why in zip(todo, results):
        if why:
            failed.append((name, why))
    print(f"Fetched {len(todo) - sum(1 for r in results if r)} of {len(names)} file(s) into {args.dir}")
    for name, why in failed:
        print(f"::error title=File not fetched::{name}: {why}")
    return 1 if failed else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    loc = sub.add_parser("locate")
    loc.add_argument("--releases", required=True)
    loc.add_argument("--out", required=True)
    loc.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    loc.add_argument("--tag")
    loc.add_argument("--files-out")
    loc.add_argument("--no-verify", action="store_true")

    fetch = sub.add_parser("fetch")
    fetch.add_argument("--catalog", required=True)
    fetch.add_argument("--dir", required=True)
    fetch.add_argument("--all", action="store_true")
    fetch.add_argument("names", nargs="*")

    args = ap.parse_args()
    if args.cmd == "locate":
        if not args.repo:
            ap.error("--repo or GITHUB_REPOSITORY is required")
        return cmd_locate(args)
    return cmd_fetch(args)


if __name__ == "__main__":
    sys.exit(main())

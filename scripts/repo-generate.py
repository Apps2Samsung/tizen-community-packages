#!/usr/bin/env python3
"""Build and sign an independent repository's manifest (docs/repositories.md).

Usage:
  repo-generate.py --input repository.input.json --out site/
                   [--key PATH | env REPO_SIGNING_KEY] [--previous URL_OR_PATH] [--site-url URL]

Reads the publisher's input file (the repository block and a list of providers in
the third-party-apps.json shape), takes each provider's newest GitHub releases,
and for every .wgt/.tpk asset records its size, SHA-256 and what the package says
about itself (package-info.py: version, app_id, package_id, required_version).
A provider that also has a newer release marked as a pre-release gets a "beta" entry
for it, with the packages whose version is higher than the stable ones: clients offer
it only to users who ask for beta versions. "beta": false on a provider in the input
turns that off.
Then it signs the result and writes into --out:

  repository.json.signed   what clients read: base64 RSA-SHA256 signature line + the JSON
  repository.json          the same JSON, unsigned, for people to read
  repository.pem           the public key, so Apps2Samsung can show its fingerprint
  index.html               with --site-url (where --out is published): a page for people,
                           with the repository's URL, key fingerprint, how to add it and its apps
  icons/<sha256>.<ext>     with --site-url: each package's own icon, taken out of the package,
                           and named in the manifest as the asset's icon + icon_digest, so
                           Apps2Samsung and TV-Store show it (they only show an icon whose bytes
                           hash to icon_digest)
  icons/none.json          the packages that were looked at and have no icon, so they are not
                           downloaded again for it every day

Finally it checks its own output with repo-validate.py, so a broken manifest is
never published.

--previous (the URL or path of the currently published repository.json.signed)
lets unchanged assets be reused without downloading them again, and keeps a
provider whose GitHub fetch failed (marked "ok": false) instead of dropping it.
A reused asset's icon is copied over from the published site; an asset published
before icons existed is downloaded once more to look for one.
GITHUB_TOKEN, when set, is sent to api.github.com (60 requests/hour without it).

The private key never touches the output folder: it comes from --key or from the
REPO_SIGNING_KEY environment variable (the PEM text), and openssl reads it from a
temporary file only this process can read.
"""

import argparse
import base64
import datetime as dt
import hashlib
import html
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
GENERATOR_ONLY = ("match", "prerelease", "beta")
MAX_ASSET_BYTES = 512 * 1024 * 1024
MAX_ICON_BYTES = 1024 * 1024   # what TV-Store takes; a Tizen icon is a 512 px PNG, well under this
USER_AGENT = "tizen-community-packages repo-generate"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def warn(msg):
    print(f"::warning::{msg}" if os.environ.get("GITHUB_ACTIONS") else f"warning: {msg}", file=sys.stderr)


def http_get(url, accept=None):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if accept:
        req.add_header("Accept", accept)
    host = urllib.parse.urlsplit(url).hostname or ""
    token = os.environ.get("GITHUB_TOKEN")
    if token and host == "api.github.com":
        req.add_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(req, timeout=60)


def releases_api_url(url):
    """Accepts https://api.github.com/repos/o/r/releases, https://github.com/o/r or o/r."""
    m = re.match(r"^(?:https://(?:api\.)?github\.com/(?:repos/)?)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:/releases)?/?$", url.strip())
    if not m:
        raise ValueError(f"{url} is not a GitHub repository or releases URL")
    return f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/releases"


def download(url, dest):
    h = hashlib.sha256()
    size = 0
    with http_get(url) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_ASSET_BYTES:
                raise ValueError(f"{url} is larger than {MAX_ASSET_BYTES} bytes")
            h.update(chunk)
            f.write(chunk)
    return size, h.hexdigest()


def image_ext(data):
    """The raster formats the clients show, by the first bytes; None for anything else (an SVG can carry scripts)."""
    if data[:4] == b"\x89PNG":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"GIF8":
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def package_icon(path):
    """The icon a package names for itself -> (bytes, extension), or None.

    A web package names it in config.xml (<icon src="icon.png"/>, icon.png when it says nothing),
    a native one in tizen-manifest.xml (<icon>name.png</icon>, a file in shared/res/). Only that
    one entry is read from the zip, and only when it is a PNG, JPEG, GIF or WebP of at most 1 MiB.
    """
    try:
        with zipfile.ZipFile(path) as z:
            infos = {i.filename: i for i in z.infolist()}
            wanted = []
            for manifest, attr in (("config.xml", "src"), ("tizen-manifest.xml", None)):
                if manifest not in infos or infos[manifest].file_size > MAX_ICON_BYTES:
                    continue
                try:
                    root = ET.fromstring(z.read(manifest))
                except ET.ParseError:
                    continue
                for el in root.iter():
                    if not isinstance(el.tag, str) or el.tag.rsplit("}", 1)[-1] != "icon":
                        continue
                    name = (el.get(attr) if attr else el.text) or ""
                    name = name.strip().replace("\\", "/").lstrip("/")
                    while name.startswith("./"):
                        name = name[2:]
                    if name:
                        wanted += [name] if attr else ["shared/res/" + name, name]
                if attr:
                    wanted.append("icon.png")
                break
            for name in wanted:
                info = infos.get(name)
                if not info or info.is_dir() or not 0 < info.file_size <= MAX_ICON_BYTES:
                    continue
                data = z.read(name)
                ext = image_ext(data)
                if ext:
                    return data, ext
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError):
        pass
    return None


class Icons:
    """The icons folder of the site being built (--site-url; without it nothing is written)."""

    def __init__(self, out, site_url):
        self.dir = os.path.join(out, "icons")
        self.base = site_url.rstrip("/") + "/icons/"
        self.none = set()      # digests of packages that have no icon, kept in icons/none.json
        try:
            with http_get(self.base + "none.json") as r:
                listed = json.loads(r.read(1 << 20).decode("utf-8"))
            self.none = {d for d in listed if isinstance(d, str)}
        except Exception:      # first run with icons, or not published yet
            pass
        self.seen = set()      # the packages of this run that have none

    def put(self, entry, data, ext):
        sha = hashlib.sha256(data).hexdigest()
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, f"{sha}.{ext}"), "wb") as f:
            f.write(data)
        entry["icon"] = f"{self.base}{sha}.{ext}"
        entry["icon_digest"] = f"sha256:{sha}"

    def add(self, entry, package_path):
        """After a download: the package's icon goes on the site and into its entry."""
        found = package_icon(package_path)
        if found:
            self.put(entry, *found)
        else:
            self.seen.add(entry["digest"])

    def carry(self, old):
        """An asset published before, with its icon on the new site -> its entry, or None to download it again."""
        if "icon" not in old:
            if old.get("digest") in self.none:
                self.seen.add(old["digest"])
                return old
            return None
        try:
            if not old["icon"].startswith(self.base):
                raise ValueError("it is not on this site")
            with http_get(old["icon"]) as r:
                data = r.read(MAX_ICON_BYTES + 1)
            ext = image_ext(data)
            if len(data) > MAX_ICON_BYTES or not ext or f"sha256:{hashlib.sha256(data).hexdigest()}" != old.get("icon_digest"):
                raise ValueError("it is not the image the manifest names")
        except Exception as e:
            warn(f"{old.get('name')}: its published icon cannot be reused ({e}); taking it from the package again")
            return None
        entry = dict(old)
        self.put(entry, data, ext)
        return entry

    def keep(self, old):
        """An asset of a provider whose fetch failed: with its icon when that can be copied over, else without."""
        if "icon" not in old:
            return old
        entry = self.carry(old)
        return entry or {k: v for k, v in old.items() if k not in ("icon", "icon_digest")}

    def finish(self):
        if self.seen:
            os.makedirs(self.dir, exist_ok=True)
            with open(os.path.join(self.dir, "none.json"), "w", encoding="utf-8") as f:
                json.dump(sorted(self.seen), f)


def without_icon(asset):
    return {k: v for k, v in asset.items() if k not in ("icon", "icon_digest")}


def previous_assets(previous):
    """browser_download_url -> asset entry, and provider id -> provider, from the published manifest."""
    by_url, by_provider = {}, {}
    if not previous:
        return by_url, by_provider
    for p in previous.get("providers", []):
        by_provider[p.get("id")] = p
        for r in p.get("releases", []) + ([p["beta"]] if isinstance(p.get("beta"), dict) else []):
            for a in r.get("assets", []):
                by_url[a.get("browser_download_url")] = a
    return by_url, by_provider


def load_previous(src, validator):
    if not src:
        return None
    try:
        if re.match(r"^https?://", src):
            with http_get(src) as r:
                data = r.read(validator.MAX_FILE_BYTES + 1)
        else:
            with open(src, "rb") as f:
                data = f.read()
        _, payload = validator.split_envelope(data)
        return json.loads(payload.decode("utf-8"))
    except Exception as e:  # first run, or the old file is gone: just build from scratch
        warn(f"no usable previous manifest at {src} ({e}); every asset is downloaded")
        return None


def version_key(version):
    """A version as its numbers, trailing zeros dropped (1.3 = 1.3.0 < 1.3.0.2 < 1.10), as build-catalog.sh compares."""
    nums = [int(n) for n in re.findall(r"[0-9]+", version or "")]
    while nums and nums[-1] == 0:
        nums.pop()
    return nums


def resolve_provider(p, prev_by_url, scanner, pkginfo, workdir, icons=None):
    """Returns (releases, beta): the provider's releases, and its beta release or None."""
    api = releases_api_url(p["url"])
    with http_get(api + "?per_page=30", "application/vnd.github+json") as r:
        releases = json.load(r)
    match = re.compile(p["match"]) if p.get("match") else None
    take = int(p.get("take", 1))

    def collect(rel):
        assets = []
        for a in rel.get("assets", []):
            name = a.get("name", "")
            if not name.lower().endswith((".wgt", ".tpk")) or (match and not match.search(name)):
                continue
            url = a["browser_download_url"]
            gh_digest = a.get("digest") if isinstance(a.get("digest"), str) else None
            old = prev_by_url.get(url)
            if old and old.get("size") == a.get("size") and (not gh_digest or gh_digest == old.get("digest")):
                # Without a site to put icons on, none is named: its address would lead nowhere.
                old = icons.carry(old) if icons else without_icon(old)
                if old:
                    assets.append(old)
                    continue
            path = os.path.join(workdir, name)
            size, sha = download(url, path)
            if gh_digest and gh_digest != f"sha256:{sha}":
                raise ValueError(f"{name}: downloaded bytes hash to {sha}, GitHub reports {gh_digest}")
            entry = {"name": name, "browser_download_url": url, "size": size, "digest": f"sha256:{sha}"}
            info = pkginfo.package_info(scanner, path)
            if not info:
                warn(f"{name} has no config.xml / tizen-manifest.xml: is it a Tizen package?")
            for src, dst in (("version", "package_version"), ("app_id", "app_id"), ("package_id", "package_id"), ("required_version", "required_version")):
                if info.get(src):
                    entry[dst] = info[src]
            if icons:
                icons.add(entry, path)
            os.remove(path)
            assets.append(entry)
        return assets

    def entry_for(rel, assets):
        return {
            "url": rel.get("url"),
            "name": (p.get("prefix") or "") + (rel.get("name") or rel.get("tag_name")),
            "tag_name": rel["tag_name"],
            "published_at": rel.get("published_at"),
            "draft": False,
            "assets": assets,
        }

    out = []
    for rel in releases:
        if rel.get("draft") or (rel.get("prerelease") and not p.get("prerelease")):
            continue
        assets = collect(rel)
        if not assets:
            continue
        out.append(entry_for(rel, assets))
        if len(out) >= take:
            break

    # The beta: the newest release marked as a pre-release that came after the newest stable
    # one, with the packages whose own version is higher than the stable package with the same
    # package id. A pre-release that carries the stable version is not a newer app. A provider
    # that lists pre-releases as its normal versions ("prerelease": true) has no beta.
    beta = None
    if out and not p.get("prerelease") and p.get("beta") is not False:
        since = out[0].get("published_at") or ""
        stable = {a["package_id"]: a.get("package_version") for a in out[0]["assets"] if a.get("package_id")}
        newer = [r for r in releases if not r.get("draft") and r.get("prerelease") and since and (r.get("published_at") or "") > since]
        for rel in sorted(newer, key=lambda r: r["published_at"], reverse=True):
            try:
                assets = collect(rel)
            except Exception as e:   # a beta is extra: never let it cost the stable release
                warn(f"{p['id']}: beta {rel.get('tag_name')} left out ({e})")
                break
            if not assets:
                continue   # a pre-release of something else in the same repository
            ahead = [a for a in assets
                     if a.get("package_id") in stable and a.get("package_version") and stable[a["package_id"]]
                     and version_key(a["package_version"]) > version_key(stable[a["package_id"]])]
            if ahead:
                beta = entry_for(rel, ahead)
            break
    return out, beta


def sign(payload, key_pem_text):
    fd, key_path = tempfile.mkstemp(prefix="repo-key-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key_pem_text)
        sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", key_path], input=payload, capture_output=True)
        if sig.returncode != 0:
            sys.exit("openssl could not sign with the key: " + sig.stderr.decode("utf-8", "replace").strip())
        pub = subprocess.run(["openssl", "pkey", "-in", key_path, "-pubout"], capture_output=True, check=True).stdout
    finally:
        os.remove(key_path)
    return base64.b64encode(sig.stdout) + b"\n" + payload, pub


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="robots" content="noindex">
<style>
:root {{ color-scheme: light dark; --bg: #f6f7f5; --surface: #ffffff; --text: #151816; --muted: #5d6660; --accent: #0b8f78; --line: #dde2de; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #101212; --surface: #1b1e1d; --text: #f0f3ef; --muted: #a9b3ae; --accent: #37ddbd; --line: #2b302e; }} }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--text); font: 16px/1.6 "Segoe UI", system-ui, sans-serif; }}
main {{ width: min(760px, calc(100% - 32px)); margin: 48px auto; }}
h1 {{ font-size: clamp(30px, 6vw, 44px); line-height: 1.1; letter-spacing: -0.03em; margin: 0 0 8px; }}
h2 {{ font-size: 20px; margin: 36px 0 12px; }}
p {{ margin: 0 0 12px; }}
.muted {{ color: var(--muted); }}
.box {{ background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 16px; margin: 0 0 12px; }}
.label {{ font-size: 13px; color: var(--muted); margin: 0 0 4px; }}
.row {{ display: flex; gap: 8px; align-items: center; }}
code {{ font: 14px/1.5 ui-monospace, Consolas, monospace; overflow-wrap: anywhere; flex: 1; }}
button {{ font: inherit; font-size: 14px; border: 0; border-radius: 8px; padding: 6px 12px; background: var(--accent); color: var(--bg); cursor: pointer; }}
ol {{ padding-left: 22px; }} li {{ margin: 0 0 6px; }}
table {{ width: 100%; border-collapse: collapse; }}
td, th {{ text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--line); vertical-align: top; }}
th {{ font-size: 13px; color: var(--muted); font-weight: 600; }}
a {{ color: var(--accent); }}
</style>
</head>
<body>
<main>
<h1>{name}</h1>
<p class="muted">{byline}</p>
{description}
<h2>Add it to Apps2Samsung</h2>
<div class="box"><p class="label">Repository URL</p><div class="row"><code id="url">{url}</code><button type="button" data-copy="url">Copy</button></div></div>
<div class="box"><p class="label">Key fingerprint: check that Apps2Samsung shows exactly this</p><div class="row"><code id="fp">{fingerprint}</code><button type="button" data-copy="fp">Copy</button></div></div>
<ol>
<li>Install <a href="https://apps2samsung.com/">Apps2Samsung</a> on your computer or phone.</li>
<li>Open <b>Settings &gt; Installing &gt; Your sources</b>, click <b>Add a source</b> and paste the URL above.</li>
<li>Apps2Samsung shows the name and the key fingerprint. If the fingerprint matches the one above, approve it.</li>
<li>Using <a href="https://github.com/Apps2Samsung/TV-Store">TV-Store</a> on the TV? In Apps2Samsung, <b>Toolbox &gt; Send sources to TV</b> adds it there too.</li>
</ol>
<p class="muted">A valid signature means these apps come from this publisher. They are not checked by Apps2Samsung: only add a repository you trust.</p>
<h2>Apps</h2>
<table><thead><tr><th>App</th><th>Category</th><th>Newest version</th></tr></thead><tbody>
{rows}
</tbody></table>
<p class="muted">Published {published}. This page is regenerated every day.</p>
</main>
<script>
document.querySelectorAll("button[data-copy]").forEach(function (b) {{
  b.addEventListener("click", function () {{
    var t = document.getElementById(b.dataset.copy).textContent;
    (navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject()).then(function () {{
      b.textContent = "Copied"; setTimeout(function () {{ b.textContent = "Copy"; }}, 1500);
    }}, function () {{ window.prompt("Copy this:", t); }});
  }});
}});
</script>
</body>
</html>
"""


def write_index(path, manifest, fingerprint, site_url):
    """A page for people at the root of the published site."""
    e = html.escape
    try:
        with open(os.path.join(HERE, "..", "data", "categories.json"), encoding="utf-8") as f:
            cat_names = {c["id"]: c["name"] for c in json.load(f)}
    except (OSError, ValueError):
        cat_names = {}
    repo = manifest["repository"]
    rows = []
    for p in manifest["providers"]:
        name = p.get("displayName") or p["id"]
        src = p.get("source_url")
        cell = f'<a href="{e(src)}">{e(name)}</a>' if src else e(name)
        newest = e(p.get("latestTag") or "n/a")
        if p.get("beta"):
            newest += f' <span class="muted">(beta: {e(p["beta"]["tag_name"])})</span>'
        rows.append(f"<tr><td>{cell}</td><td>{e(cat_names.get(p['category'], 'Other'))}</td>"
                    f"<td>{newest}</td></tr>")
    byline = "Tizen apps by " + e(repo["maintainer"])
    if repo.get("homepage"):
        byline += f' · <a href="{e(repo["homepage"])}">{e(repo["homepage"])}</a>'
    page = PAGE.format(
        title=e(repo["name"]), name=e(repo["name"]), byline=byline,
        description=f"<p>{e(repo['description'])}</p>" if repo.get("description") else "",
        url=e(site_url.rstrip("/") + "/repository.json.signed"), fingerprint=e(fingerprint),
        rows="\n".join(rows), published=e(manifest["generatedAt"].replace("T", " ").replace("Z", " UTC")))
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build and sign an independent repository's manifest.")
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--key", help="private key PEM file (default: the REPO_SIGNING_KEY environment variable)")
    ap.add_argument("--previous", help="URL or path of the currently published repository.json.signed")
    ap.add_argument("--site-url", help="where --out is published; also writes index.html, a page for people")
    a = ap.parse_args(argv)

    if a.key:
        with open(a.key, encoding="utf-8") as f:
            key_text = f.read()
    else:
        key_text = os.environ.get("REPO_SIGNING_KEY", "")
    if "PRIVATE KEY" not in key_text:
        sys.exit("no signing key: pass --key or set REPO_SIGNING_KEY to the PEM text of the private key")

    validator = load("repo_validate", "repo-validate.py")
    pkginfo = load("package_info", "package-info.py")
    scanner = pkginfo.load_scanner()

    with open(a.input, encoding="utf-8") as f:
        spec = json.load(f)
    previous = load_previous(a.previous, validator)
    prev_by_url, prev_by_provider = previous_assets(previous)

    icons = None
    if a.site_url:
        if a.site_url.startswith("https://"):
            icons = Icons(a.out, a.site_url)
        else:
            warn("--site-url is not an https:// address, so the apps' icons are left out")
    providers = []
    workdir = tempfile.mkdtemp(prefix="repo-generate-")
    try:
        for p in spec["providers"]:
            entry = {k: v for k, v in p.items() if k not in GENERATOR_ONLY}
            try:
                entry["url"] = releases_api_url(p["url"])
                releases, beta = resolve_provider(p, prev_by_url, scanner, pkginfo, workdir, icons)
                if not releases:
                    warn(f"{p['id']}: no release with a .wgt/.tpk asset; left out")
                    continue
                entry.update(ok=True, latestTag=releases[0]["tag_name"], releases=releases)
                if beta:
                    entry["beta"] = beta
            except Exception as e:
                old = prev_by_provider.get(p["id"])
                if not old or not old.get("releases"):
                    warn(f"{p['id']}: {e}; left out (nothing published before to fall back on)")
                    continue
                warn(f"{p['id']}: {e}; keeping the previously published releases")
                kept = [dict(r, assets=[icons.keep(x) if icons else without_icon(x) for x in r.get("assets", [])]) for r in old["releases"]]
                entry.update(ok=False, latestTag=old.get("latestTag", ""), releases=kept)
                if isinstance(old.get("beta"), dict) and p.get("beta") is not False and not p.get("prerelease"):
                    entry["beta"] = dict(old["beta"], assets=[icons.keep(x) if icons else without_icon(x) for x in old["beta"].get("assets", [])])
            for r in entry["releases"] + ([entry["beta"]] if "beta" in entry else []):
                for k in [k for k, v in r.items() if v is None]:
                    del r[k]
            providers.append(entry)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    if not providers:
        sys.exit("no provider produced any package: nothing to publish")

    manifest = {
        "schemaVersion": 1,
        "repository": spec["repository"],
        "generatedAt": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "providers": providers,
    }
    payload = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    signed, pub = sign(payload, key_text)

    os.makedirs(a.out, exist_ok=True)
    if icons:
        icons.finish()
    paths = {name: os.path.join(a.out, name) for name in ("repository.json.signed", "repository.json", "repository.pem")}
    with open(paths["repository.json.signed"], "wb") as f:
        f.write(signed)
    with open(paths["repository.json"], "wb") as f:
        f.write(payload)
    with open(paths["repository.pem"], "wb") as f:
        f.write(pub)

    try:
        _, fp = validator.validate(signed, paths["repository.pem"])
    except validator.Rejected as e:
        sys.exit(f"the generated manifest does not validate [{e.reason}]: {e}")
    if a.site_url:
        write_index(os.path.join(a.out, "index.html"), manifest, fp, a.site_url)
    files = sum(len(r["assets"]) for p in providers for r in p["releases"])
    with_icon = sum("icon" in x for p in providers for r in p["releases"] for x in r["assets"])
    betas = sum("beta" in p for p in providers)
    print(f"signed {len(providers)} providers, {files} files, {with_icon} with an icon, {betas} with a beta -> {paths['repository.json.signed']}")
    print(f"key fingerprint: {fp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

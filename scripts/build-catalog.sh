#!/usr/bin/env bash
# Compile packages/*.json into catalog.json, the per-file index Apps2Samsung
# reads from the community release to filter by category and fold variants.
#
# One entry per shipped file (output_name), keyed to the package it came from.
# "group" folds files into one app: explicit "group" wins, a package with
# several assets[] folds by itself (group = name), anything else stands alone.
# "variant" labels a file inside its group; it defaults to the file name.
# Disabled packages are left out, like everywhere else downstream.
# "user_settings" is copied through as-is when the package declares it.
# "categories" ({id: English name}, key order = display order) and "category_colors"
# ({id: "#RRGGBB"}) come from data/categories.json, the one list of categories; the
# manifests are checked against it first (scripts/check-categories.py).
# "adult": true is copied onto each of the package's files when the package
# declares it, so Apps2Samsung can hide those entries until the user turns on
# its 18+ toggle (a group is adult when any of its files is). Left out when false.
# "flags" (e.g. ["root"]) is copied onto each of the package's files when the
# package declares it, so Apps2Samsung can warn before installing.
# "cert_level": "partner" is copied onto each of the package's files when the
# package declares it, so Apps2Samsung and TV-Store sign it with a Partner certificate.
# "preview_image" (an https URL) is copied onto each of the package's files when the
# package declares it: the screenshot Apps2Samsung and TV-Store show on the app's card.
# "moved_to" ({url, fingerprint}) is copied onto each of the package's files when the
# package declares it: the app now lives in an independent repository, and Apps2Samsung
# offers to add that repository with the fingerprint pre-approved (docs/repositories.md).
# Disabled packages with a "removed" block are listed under top-level "removed" (one entry
# per package, never in "apps"): name, repo, category, reason, note, files, since, and the
# package_ids / app_ids its files had, so Apps2Samsung and TV-Store can flag an installed
# copy and answer a search with why it is gone. The ids and "since" are carried from
# prev-catalog (the previous release's catalog.json), where the package's files were still in
# "apps" or already in "removed", matched by repo and file name; ids the "removed" block names
# itself are added (for an app no recent release still lists). "since" is today the first time
# a package shows up as removed.
# "beta" ({file, sha256, version, app_id, package_id, required_version}) is added to a file's
# entry when its beta is in shipped-dir as <file>.beta (Overscan.wgt.beta): the newest
# prerelease of a "release" package or the beta_branch build of a "build" package
# (sync-packages.yml), and only when the version in the
# beta file is higher than the version in the stable file: a prerelease that carries the same
# version is not a newer app. The ids and version are read from the beta file itself.
#
# Usage: scripts/build-catalog.sh [packages-dir] [out-file] [shipped-dir] [prev-catalog]   (run from the repo root)
# With shipped-dir, entries whose file is not in that directory are dropped, so
# the catalog never lists a build that failed and did not make the bundle, and
# each remaining entry gets "version", "app_id" and "package_id" read from the
# manifest inside its file (scripts/package-info.py): the version the TV will
# report once installed, and the ids Apps2Samsung matches installed apps on
# (Apps2Samsung/Apps2Samsung#820). Fields are left out, never empty, when a
# manifest does not carry them.
set -euo pipefail

PKG_DIR="${1:-packages}"
OUT="${2:-catalog.json}"
SHIPPED_DIR="${3:-}"
PREV="${4:-}"

shopt -s nullglob
files=("$PKG_DIR"/*.json)
if [ ${#files[@]} -eq 0 ]; then
  echo "ERROR: no package manifests found in $PKG_DIR/" >&2
  exit 1
fi

CATEGORIES="$(dirname "$0")/../data/categories.json"
python3 -I "$(dirname "$0")/check-categories.py" --categories "$CATEGORIES" "${files[@]}" >&2

jq -s --slurpfile cats "$CATEGORIES" '
  def strip_ext: sub("\\.(wgt|tpk)$"; "");
  def entries:
    . as $p
    | (if has("assets") then
         [ .assets[] | { file: .output_name, variant: (.variant // (.output_name | strip_ext)) } ]
       else
         [ { file: .output_name, variant: ($p.variant // ($p.output_name | strip_ext)) } ]
       end)
    | map({
        file,
        name: $p.name,
        description: $p.description,
        category: $p.category,
        group: ($p.group // (if ($p.assets // [] | length) > 1 then $p.name else null end)),
        variant,
        repo: $p.repo,
        host: ($p.host // "github")
      } + (if $p.user_settings then { user_settings: $p.user_settings } else {} end)
        + (if $p.adult == true then { adult: true } else {} end)
        + (if $p.flags then { flags: $p.flags } else {} end)
        + (if $p.cert_level == "partner" then { cert_level: "partner" } else {} end)
        + (if $p.preview_image then { preview_image: $p.preview_image } else {} end)
        + (if $p.moved_to then { moved_to: $p.moved_to } else {} end));
  {
    schemaVersion: 1,
    categories: ( $cats[0] | map({ (.id): .name }) | add ),
    category_colors: ( $cats[0] | map(select(.color) | { (.id): .color }) | add ),
    apps: ( map(select(.enabled != false)) | map(entries) | add | sort_by(.file | ascii_downcase) ),
    removed: ( map(select(.enabled == false and .removed))
               | map({ name: (.group // .name), repo, host: (.host // "github"), category, reason: .removed.reason,
                       files: (if has("assets") then [ .assets[].output_name ] else [ .output_name ] end) }
                     + (if .removed.note then { note: .removed.note } else {} end)
                     + (if .removed.package_ids then { package_ids: .removed.package_ids } else {} end)
                     + (if .removed.app_ids then { app_ids: .removed.app_ids } else {} end))
               | sort_by(.name | ascii_downcase) )
  }
' "${files[@]}" > "$OUT"

# Removed entries: ids and first-removed date from the previous release, when there is one.
# Read from a file, not --argjson: one argument is capped at 128 KB on Linux (exit 126,
# "Argument list too long"), and the catalog has outgrown that.
prev_file=$(mktemp)
echo '{}' > "$prev_file"
if [ -n "$PREV" ] && [ -s "$PREV" ] && jq -e . "$PREV" >/dev/null 2>&1; then cp "$PREV" "$prev_file"; fi
tmp=$(mktemp)
jq --slurpfile prevs "$prev_file" --arg today "$(date -u +%F)" '
  $prevs[0] as $prev |
  # Matched per file, not per repo: a repo can have a live manifest beside a retired one (a Lite
  # build that replaced the full app), and the live files must not lend their ids to it.
  def mine($r; $files): (.repo // "" | ascii_downcase) == $r
                        and ((.file // null) as $f | if $f then ($files | index($f)) != null
                             else ((.files // []) | any(. as $g | $files | index($g))) end);
  def ids($e; $r; $k): ($e[$k + "s"] // [])
               + [ ($prev.apps // [])[] | select(mine($r; $e.files)) | .[$k] // empty ]
               + [ ($prev.removed // [])[] | select(mine($r; $e.files)) | (.[$k + "s"] // [])[] ]
               | unique;
  .removed |= map(
    (.repo | ascii_downcase) as $r
    | . as $e
    | . + { since: ([ ($prev.removed // [])[] | select(mine($r; $e.files)) | .since // empty ][0] // $today) }
        + (ids($e; $r; "package_id") as $p | if ($p | length) > 0 then { package_ids: $p } else {} end)
        + (ids($e; $r; "app_id") as $a | if ($a | length) > 0 then { app_ids: $a } else {} end))
' "$OUT" > "$tmp"
mv "$tmp" "$OUT"
rm -f "$prev_file"

if [ -n "$SHIPPED_DIR" ]; then
  shipped=$(cd "$SHIPPED_DIR" && ls -1 2>/dev/null | jq -R . | jq -s .)
  tmp=$(mktemp)
  jq --argjson shipped "$shipped" '.apps |= map(select(.file as $f | $shipped | index($f)))' "$OUT" > "$tmp" && mv "$tmp" "$OUT"

  # What each file says about itself: version + ids from its manifest.
  info=$(mktemp)
  python3 "$(dirname "$0")/package-info.py" "$SHIPPED_DIR" > "$info"
  jq --slurpfile info "$info" '.apps |= map(. + ($info[0][.file] // {}))' "$OUT" > "$tmp" && mv "$tmp" "$OUT"

  # Betas: <file>.beta beside a shipped file, when its version is higher. Versions compare
  # by their numbers, trailing zeros dropped (1.3 = 1.3.0 < 1.3.0.2 < 1.10).
  sums=$(cd "$SHIPPED_DIR" && for f in *.beta; do printf '%s\t%s\n' "$f" "$(sha256sum "$f" | cut -d' ' -f1)"; done \
           | jq -R 'split("\t") | { (.[0]): .[1] }' | jq -s 'add // {}')
  jq --slurpfile info "$info" --argjson sums "$sums" '
    def vnum: [ scan("[0-9]+") | tonumber ] | until(length == 0 or .[-1] != 0; .[:-1]);
    .apps |= map((.file + ".beta") as $b | ($info[0][$b] // {}) as $i
                 | if $sums[$b] and .version and $i.version and (($i.version | vnum) > (.version | vnum))
                   then . + { beta: ({ file: $b, sha256: $sums[$b] } + $i) } else . end)
  ' "$OUT" > "$tmp" && mv "$tmp" "$OUT"
  rm -f "$info"
  echo "Manifest info for $(jq '[.apps[] | select(.version)] | length' "$OUT") of $(jq '.apps | length' "$OUT") files"
fi

echo "Wrote $OUT: $(jq '.apps | length' "$OUT") files ($(jq '[.apps[] | select(.beta)] | length' "$OUT") with a beta), $(jq '[.apps[] | .group // .file] | unique | length' "$OUT") apps, $(jq '.removed | length' "$OUT") removed ($(jq '[.removed[] | select(.package_ids)] | length' "$OUT") with ids)"

#!/usr/bin/env bash
# Publish one community bundle: create the release as a draft, upload every
# file at a bounded pace, check that all of them arrived, and only then make
# the release public.
#
# softprops/action-gh-release starts every upload at once. With more than
# ~200 files that is over GitHub's limit of 100 concurrent requests, so from
# community-986 on each run died with "You have exceeded a secondary rate
# limit" and left a half-filled draft behind (discussion #362). Here a few
# workers upload with a pause between files, a rate-limit answer stops the
# round and waits before the next one, and each round only sends what the
# release does not hold yet. A re-run of the same workflow run resumes its
# own draft instead of starting over.
#
# Users never see a partial bundle: the release stays a draft until the
# asset list matches the local files by name and size.
#
# Usage: publish-release.sh <tag> <title> <notes-file> <file>...
# Env:   GH_TOKEN, GITHUB_REPOSITORY, GITHUB_SHA (required)
#        UPLOAD_JOBS (3), UPLOAD_PAUSE seconds per worker per file (2),
#        UPLOAD_ROUNDS (6), RATE_WAIT seconds x round after a rate limit (90)
set -uo pipefail

tag="${1:?usage: publish-release.sh <tag> <title> <notes-file> <file>...}"
title="${2:?missing title}"
notes_file="${3:?missing notes file}"
shift 3
[ "$#" -gt 0 ] || { echo "::error::No files to publish."; exit 1; }

: "${GH_TOKEN:?GH_TOKEN is not set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is not set}"
: "${GITHUB_SHA:?GITHUB_SHA is not set}"
jobs="${UPLOAD_JOBS:-3}"
pause="${UPLOAD_PAUSE:-2}"
rounds="${UPLOAD_ROUNDS:-6}"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# gh api with retries: GitHub answered "Server Error" on plain list calls in
# the failed runs, and a secondary rate limit clears after a wait.
api() {
  local attempt out
  for attempt in 1 2 3 4 5; do
    if out=$(gh api "$@" 2>"$work/api.err"); then
      printf '%s' "$out"
      return 0
    fi
    echo "gh api $1 failed (attempt $attempt): $(tr '\n' ' ' < "$work/api.err")" >&2
    [ "$attempt" -lt 5 ] && sleep $((attempt * 20))
  done
  return 1
}

# id<TAB>tag<TAB>draft (true/false) for the 100 newest releases, drafts included.
# Through GraphQL on purpose: the REST listing carries every asset of every
# release, and with ~200 assets a release GitHub answers a page of 100 with
# "Server Error" (the first run of this script, community-995, died on it).
list_releases() {
  api graphql \
    -f query='query($o: String!, $n: String!) { repository(owner: $o, name: $n) { releases(first: 100, orderBy: {field: CREATED_AT, direction: DESC}) { nodes { databaseId tagName isDraft } } } }' \
    -f o="${GITHUB_REPOSITORY%%/*}" -f n="${GITHUB_REPOSITORY#*/}" \
    --jq '.data.repository.releases.nodes[] | [.databaseId, .tagName, .isDraft] | @tsv'
}

# name<TAB>size<TAB>state<TAB>id for every asset the release holds.
list_assets() {
  api --paginate "repos/$GITHUB_REPOSITORY/releases/$release_id/assets?per_page=100" \
    --jq '.[] | [.name, .size, .state, .id] | @tsv'
}

# One upload. Runs in an xargs worker, so it only reports through its exit
# code and two files: $work/failed (try again next round) and
# $work/ratelimited (stop this round and wait).
upload_one() {
  local file="$1" name code resp
  [ -e "$work/ratelimited" ] && exit 255
  name=$(basename "$file")
  resp=$(mktemp -p "$work")
  code=$(curl -sS -o "$resp" -w '%{http_code}' --connect-timeout 30 --max-time 900 \
    -X POST \
    -H "Authorization: Bearer $GH_TOKEN" \
    -H "Accept: application/vnd.github+json" \
    -H "X-GitHub-Api-Version: 2022-11-28" \
    -H "Content-Type: application/octet-stream" \
    --data-binary "@$file" \
    --url-query "name=$name" \
    "https://uploads.github.com/repos/$GITHUB_REPOSITORY/releases/$release_id/assets" 2>>"$work/curl.err") || code="000"
  case "$code" in
    201)
      echo "Uploaded $name"
      ;;
    403|429)
      echo "Rate limited on $name (HTTP $code): $(head -c 200 "$resp" | tr '\n' ' ')"
      echo "$name" >> "$work/failed"
      touch "$work/ratelimited"
      exit 255   # tells xargs to start no further uploads
      ;;
    *)
      # 422 "already_exists" means an earlier attempt did land; the next
      # round's asset list settles that either way.
      echo "Upload of $name failed (HTTP $code): $(head -c 200 "$resp" | tr '\n' ' ')"
      echo "$name" >> "$work/failed"
      ;;
  esac
  rm -f "$resp"
  sleep "$pause"
}
export -f upload_one
export work release_id="" GH_TOKEN GITHUB_REPOSITORY pause

# --- Local files: name<TAB>size<TAB>path ---
: > "$work/local.tsv"
for f in "$@"; do
  [ -f "$f" ] || continue
  printf '%s\t%s\t%s\n' "$(basename "$f")" "$(stat -c %s "$f")" "$f" >> "$work/local.tsv"
done
total=$(wc -l < "$work/local.tsv")
[ "$total" -gt 0 ] || { echo "::error::None of the given files exist."; exit 1; }
dupes=$(cut -f1 "$work/local.tsv" | sort | uniq -d)
[ -z "$dupes" ] || { echo "::error::Two files share an asset name: $(echo "$dupes" | tr '\n' ' ')"; exit 1; }

# --- Find this run's release (a draft is not reachable by tag) or create it ---
all_releases=$(list_releases) || { echo "::error::Could not list releases."; exit 1; }
existing=$(printf '%s\n' "$all_releases" | awk -F'\t' -v t="$tag" '$2 == t { print $1 "\t" $3; exit }')
if [ -n "$existing" ]; then
  release_id=$(echo "$existing" | cut -f1)
  is_draft=$(echo "$existing" | cut -f2)
  echo "Release for $tag already exists (id $release_id, draft=$is_draft) - resuming it."
else
  jq -n --arg tag "$tag" --arg name "$title" --arg sha "$GITHUB_SHA" --rawfile body "$notes_file" \
    '{tag_name: $tag, name: $name, target_commitish: $sha, body: $body, draft: true}' > "$work/create.json"
  release_id=$(api --method POST "repos/$GITHUB_REPOSITORY/releases" --input "$work/create.json" --jq '.id') \
    || { echo "::error::Could not create the draft release for $tag."; exit 1; }
  is_draft=true
  echo "Created draft release $release_id for $tag."
fi

# --- Upload until the release holds every file ---
complete=false
for round in $(seq 1 "$rounds"); do
  remote=$(list_assets) || { echo "::error::Could not list the assets of release $release_id."; exit 1; }

  # Drop what must not stay: half-uploaded assets, and files whose size
  # differs from the local one (a cut-off upload, or a resumed draft).
  : > "$work/missing"
  while IFS=$'\t' read -r name size path; do
    line=$(printf '%s\n' "$remote" | awk -F'\t' -v n="$name" '$1 == n' | head -n 1)
    if [ -n "$line" ]; then
      r_size=$(echo "$line" | cut -f2); r_state=$(echo "$line" | cut -f3); r_id=$(echo "$line" | cut -f4)
      if [ "$r_state" = "uploaded" ] && [ "$r_size" = "$size" ]; then
        continue
      fi
      echo "Replacing $name (remote state=$r_state size=$r_size, local size=$size)"
      api --method DELETE "repos/$GITHUB_REPOSITORY/releases/assets/$r_id" >/dev/null \
        || echo "::warning::Could not delete the broken asset $name."
    fi
    printf '%s\0' "$path" >> "$work/missing"
  done < "$work/local.tsv"

  count=$(tr -cd '\0' < "$work/missing" | wc -c)
  if [ "$count" -eq 0 ]; then
    complete=true
    break
  fi
  echo "Round $round of $rounds: uploading $count of $total files ($jobs at a time)."

  rm -f "$work/failed" "$work/ratelimited"
  xargs -0 -P "$jobs" -I{} bash -c 'upload_one "$1"' _ {} < "$work/missing" || true

  if [ -e "$work/ratelimited" ]; then
    wait_s=$((round * ${RATE_WAIT:-90}))
    echo "::warning title=Rate limited::GitHub rate limited the uploads; waiting ${wait_s}s before round $((round + 1))."
    sleep "$wait_s"
  elif [ -e "$work/failed" ]; then
    echo "$(wc -l < "$work/failed") uploads failed; retrying them in 20s."
    sleep 20
  fi
done

if [ "$complete" != "true" ]; then
  # The last round may have finished the job; look once more before giving up.
  remote=$(list_assets) || remote=""
  short=""
  while IFS=$'\t' read -r name size path; do
    printf '%s\n' "$remote" | awk -F'\t' -v n="$name" -v s="$size" '$1 == n && $2 == s && $3 == "uploaded" {found=1} END {exit !found}' \
      || short="$short $name"
  done < "$work/local.tsv"
  if [ -n "$short" ]; then
    [ -s "$work/curl.err" ] && tail -n 20 "$work/curl.err"
    echo "::error title=Bundle not published::$tag is still missing files after $rounds rounds:$short. The release stays a draft; re-run this job to resume it."
    exit 1
  fi
fi
echo "All $total files are on release $release_id."

# --- Publish ---
# Not when a bundle with a higher number is public already: this is then a
# re-run of an older run. Its catalog was planned on the bundle before that
# one, so publishing it (as the latest release) would take back what the
# newer bundle changed. The draft stays; the next run removes it.
number="${tag#community-}"
case "$number" in ''|*[!0-9]*) number="" ;; esac
if [ "$is_draft" = "true" ] && [ -n "$number" ]; then
  published=$(list_releases) || { echo "::error::Could not list releases to check that $tag is still the newest bundle. Re-run this job to publish it."; exit 1; }
  newer=$(printf '%s\n' "$published" | awk -F'\t' -v current="$number" '
    $3 == "false" && $2 ~ /^community-[0-9]+$/ { n = substr($2, 11) + 0; if (n > current + 0 && n > max) max = n }
    END { if (max) print "community-" max }')
  if [ -n "$newer" ]; then
    echo "::error title=Bundle not published::$newer is already published and is newer than $tag. $tag stays a draft and is not published."
    exit 1
  fi
fi
if [ "$is_draft" = "true" ]; then
  api --method PATCH "repos/$GITHUB_REPOSITORY/releases/$release_id" \
    -F draft=false -f make_latest=true --jq '.html_url' \
    || { echo "::error::All files are uploaded, but publishing $tag failed. Re-run this job to publish it."; exit 1; }
  echo
  echo "Published $tag."
fi

# --- Clear drafts that earlier failed runs left behind (best effort) ---
# Only drafts named community-<lower run number>: a draft never reached users,
# and enough of them push the last good bundle out of detect-changes' window
# of 20 releases, which would force a full rebuild.
current="${tag#community-}"
case "$current" in ''|*[!0-9]*) exit 0 ;; esac
stale=$(list_releases | awk -F'\t' '$3 == "true" && $2 ~ /^community-[0-9]+$/ { print $1 "\t" $2 }') || exit 0
while IFS=$'\t' read -r id old_tag; do
  [ -n "$id" ] || continue
  [ "${old_tag#community-}" -lt "$current" ] || continue
  if gh api --method DELETE "repos/$GITHUB_REPOSITORY/releases/$id" >/dev/null 2>&1; then
    gh api --method DELETE "repos/$GITHUB_REPOSITORY/git/refs/tags/$old_tag" >/dev/null 2>&1 || true
    echo "Removed the unpublished draft $old_tag left by a failed run."
  fi
done <<< "$stale"
exit 0

#!/usr/bin/env python3
"""Is an issue opened from one of the issue forms filled in well enough to review?

Reads one issue (the GitHub API's JSON for it) and checks the answers of the
"Contribute an App" or "Request a New App" form in its body: required fields
that are empty or still the placeholder, a repository that is not owner/repo or
does not exist, an output filename that is no .wgt/.tpk, a release or build
without a branch, a release without a package attached, required confirmations
left unticked. An issue that was not made from either form is left alone.

The issue body is untrusted text: it is only parsed, never run, and the one
thing taken from it into a request is an owner/repo that matched REPO first.

Writes a JSON result ({"form", "problems", "notes"}) and, with --md, the comment
for the issue. Always exits 0: the workflow decides what to do with the result.

usage: check-issue-form.py --issue issue.json [--categories data/categories.json]
                           [--md comment.md] [--json result.json] [--offline]
       GITHUB_TOKEN (or GH_TOKEN) is used for the lookups when set.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

MARKER = "<!-- form-check -->"
STALE_DAYS = 5  # .github/workflows/stale.yml: 3 days to the warning, 2 more to the close

REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REPO_URL = re.compile(r"^https?://(?:www\.)?(github|gitlab)\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$")
OUTPUT_NAME = re.compile(r"^[A-Za-z0-9_.+-]+\.(wgt|tpk)$")
URL = re.compile(r"^https?://[^\s/]+\.[^\s]+$")
PACKAGE_ASSET = re.compile(r"\.(wgt|tpk|zip)$", re.I)
HEADING = re.compile(r"^###\s+(.*?)\s*$")
CHECKBOX = re.compile(r"^- \[([ xX])\]\s+(.*?)\s*$")

# The heading of every form field, without its emoji. Text under any other "###" line
# (one the submitter typed in a text area) stays part of the field above it.
CONTRIBUTE_FIELDS = {
    "App name": "name",
    "Description": "description",
    "Category": "category",
    "Repository (owner/repo)": "repo",
    "Source type": "source",
    "Source code": "source_code",
    "Self-updating": "self_updating",
    "Pricing": "pricing",
    "Output filename": "output_name",
    "Branch": "branch",
    "Direct URL": "url",
    "Project path": "project_path",
    "Build extras / multiple .wgt files (optional)": "build_extras",
    "License": "license",
    "Confirmations": "checks",
    "Notes (optional)": "notes",
}
REQUEST_FIELDS = {
    "App name": "name",
    "Description": "description",
    "Source or homepage": "link",
    "License (if known)": "license",
    "Additional info (optional)": "info",
    "Before submitting": "checks",
}
PLACEHOLDERS = {
    "name": {"my tizen app", "app name"},
    "description": {"a short description of what the app does."},
    "repo": {"yourname/your-app", "owner/repo"},
    "output_name": {"myapp.wgt"},
    "url": {"https://example.com/myapp.wgt"},
    "link": {"https://github.com/owner/repo"},
}
# The confirmations the contribution form requires, by how each one starts.
REQUIRED_CHECKS = [
    "The app is open source",
    "I'm the author",
    "Closed source only",
    "It ships no content sources",
    "If it's a fork",
    "Virus/malware-free",
]
ADULT_CHECK = "This app is for adults only"


def parse_form(body, fields):
    """{field id: answer} for the headings in fields; an unanswered field is ''."""
    answers = {}
    current = None
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        match = HEADING.match(line)
        if match:
            label = re.sub(r"^[^A-Za-z0-9]+", "", match.group(1))
            field = fields.get(label)
            if field and field not in answers:
                current = field
                answers[current] = []
                continue
        if current:
            answers[current].append(line)
    return {
        field: "" if text == "_No response_" else text
        for field, text in ((field, "\n".join(lines).strip()) for field, lines in answers.items())
    }


def which_form(body):
    """('contribution' | 'request' | None, answers)."""
    contribution = parse_form(body, CONTRIBUTE_FIELDS)
    if "repo" in contribution and "source" in contribution:
        return "contribution", contribution
    request = parse_form(body, REQUEST_FIELDS)
    if "link" in request and "checks" in request:
        return "request", request
    return None, {}


def is_blank(answers, field):
    value = answers.get(field, "").strip()
    return not value or value.lower() in PLACEHOLDERS.get(field, set())


def unticked(answer, wanted):
    """The wanted checkbox labels (by prefix) that are not ticked in a checkboxes answer."""
    ticked = [m.group(2) for m in map(CHECKBOX.match, answer.split("\n")) if m and m.group(1) != " "]
    return [w for w in wanted if not any(label.startswith(w) for label in ticked)]


def code(text):
    """text as inline code that cannot break out of the comment's Markdown."""
    return "`" + re.sub(r"[`\r\n|<>@]", " ", text)[:80].strip() + "`"


class GitHub:
    """Read-only lookups. Any answer other than a clear 200 or 404 counts as unknown."""

    def __init__(self, token, offline=False):
        self.token = token
        self.offline = offline

    def get(self, path):
        """(status, parsed JSON or None); status is None when the lookup itself failed."""
        if self.offline:
            return None, None
        request = urllib.request.Request("https://api.github.com/" + path, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "issue-form-check",
        })
        if self.token:
            request.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return (404, None) if error.code == 404 else (None, None)
        except (urllib.error.URLError, OSError, ValueError):
            return None, None


def check_name(answers, problems):
    name = answers.get("name", "")
    if is_blank(answers, "name") or re.search(r"<[^>]*>", name):
        problems.append("**App name**: give the app's name (the form's placeholder is still there, or the field is empty).")
    elif URL.match(name):
        problems.append("**App name**: give the app's name, not a link.")


def check_contribution(answers, categories, github):
    problems, notes = [], []
    check_name(answers, problems)

    description = answers.get("description", "")
    if is_blank(answers, "description"):
        problems.append("**Description**: one line that says what the app does.")
    elif "|" in description or "\n" in description:
        problems.append("**Description**: one line, without `|` characters.")

    category = answers.get("category", "").strip()
    if not category:
        problems.append("**Category**: one of " + ", ".join(f"`{c}`" for c in categories) + ".")
    elif categories and category.lower() not in categories:
        notes.append(f"**Category**: {code(category)} is not one of " + ", ".join(f"`{c}`" for c in categories)
                     + ". Fine if it is a suggestion for a new category; otherwise please pick one of these.")

    source = answers.get("source", "").strip()
    if source not in ("release", "build", "direct"):
        problems.append("**Source type**: choose `release`, `build` or `direct`.")

    # owner/repo, or the same thing pasted as a link.
    repo = answers.get("repo", "").strip()
    host = "github"
    link = REPO_URL.match(repo)
    if link:
        host, repo = link.group(1), link.group(2)
    repo_data = None
    if is_blank(answers, "repo") or not REPO.match(repo):
        problems.append("**Repository**: give it as `owner/repo` (for example `yourname/your-app`), and make sure it is public.")
        repo = ""
    elif host == "github":
        status, repo_data = github.get("repos/" + repo)
        if status == 404:
            problems.append(f"**Repository**: {code(repo)} does not exist on GitHub or is not public.")
            repo = ""

    output_name = answers.get("output_name", "").strip()
    if is_blank(answers, "output_name") or not OUTPUT_NAME.match(output_name):
        problems.append("**Output filename**: one filename that ends in `.wgt` or `.tpk`, without spaces (for example `MyApp.wgt`).")

    branch = answers.get("branch", "").strip()
    if source in ("release", "build"):
        if not branch:
            default = (repo_data or {}).get("default_branch")
            hint = f" Your repository's default branch is `{default}`." if default and REPO.match(default + "/x") else ""
            problems.append(f"**Branch**: required for `{source}`.{hint}")
        elif repo and host == "github":
            status, _ = github.get(f"repos/{repo}/branches/{urllib.parse.quote(branch, safe='')}")
            if status == 404:
                problems.append(f"**Branch**: {code(repo)} has no branch {code(branch)}.")

    if source == "direct" and (is_blank(answers, "url") or not URL.match(answers.get("url", "").strip())):
        problems.append("**Direct URL**: required for `direct`: the full `https://` link to the `.wgt` or `.tpk`.")

    if source == "release" and repo and host == "github":
        status, releases = github.get(f"repos/{repo}/releases?per_page=20")
        if status == 200 and not any(
            PACKAGE_ASSET.search(asset.get("name", ""))
            for release in releases if not release.get("draft")
            for asset in release.get("assets", [])
        ):
            problems.append(f"**Source type**: `release` needs a GitHub release with the `.wgt` or `.tpk` attached; {code(repo)} has none.")

    license_text = answers.get("license", "")
    if not license_text.strip():
        problems.append("**License**: the app's license, for example `MIT` or `GPL-3.0`.")
    elif answers.get("source_code", "").startswith("Closed source") and "http" not in license_text + answers.get("notes", ""):
        problems.append("**License**: for a closed-source app, link where you allow redistribution (a LICENSE file, a README line, or a public issue or discussion).")

    if "checks" not in answers:
        problems.append("**Confirmations**: the list of confirmations is missing.")
    else:
        missing = unticked(answers["checks"], REQUIRED_CHECKS)
        if missing:
            problems.append("**Confirmations**: not ticked: " + "; ".join(f'"{m}..."' for m in missing)
                            + ". An app these do not hold for cannot be added.")
        if not unticked(answers["checks"], [ADULT_CHECK]):
            notes.append("**Confirmations**: you ticked *adults only (18+)*. That is for pornography or other sexually "
                         "explicit content, and it hides the app until the user opts in. Untick it if that is not your app.")
    return problems, notes


def check_request(answers):
    problems = []
    check_name(answers, problems)
    if is_blank(answers, "description"):
        problems.append("**Description**: what does the app do, and why should it be included?")
    link = answers.get("link", "").strip()
    if is_blank(answers, "link") or not (URL.match(link) or REPO.match(link)):
        problems.append("**Source or homepage**: a link to the app's repository or homepage.")
    if unticked(answers.get("checks", ""), ["This isn't a commercial streaming app"]):
        problems.append("**Before submitting**: the box is not ticked. Commercial streaming apps, modded builds, apps with "
                        "built-in unlicensed content and rebrands cannot be added.")
    return problems, []


def comment(author, problems, notes):
    """The comment for the issue; '' when there is nothing to say."""
    lines = [MARKER]
    if problems:
        lines += [
            f"@{author} thanks for the submission. The form is not complete yet, so it will not be reviewed until this is fixed:",
            "",
            *[f"{number}. {problem}" for number, problem in enumerate(problems, 1)],
        ]
        if notes:
            lines += ["", "Also worth a look:", "", *[f"- {note}" for note in notes]]
        lines += [
            "",
            "Please **edit this issue** (the `...` menu at the top right of your post, then *Edit*) instead of opening a new one: "
            "this check runs again on every edit.",
            f"An issue that stays incomplete is closed automatically after {STALE_DAYS} days without activity.",
        ]
    elif notes:
        lines += [
            f"@{author} thanks for the submission. The form is complete; a maintainer will take a look. One thing to check first:"
            if len(notes) == 1 else
            f"@{author} thanks for the submission. The form is complete; a maintainer will take a look. A few things to check first:",
            "",
            *[f"- {note}" for note in notes],
        ]
    else:
        return ""
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--issue", required=True, help="the issue as the GitHub API returns it (JSON)")
    parser.add_argument("--categories", default="data/categories.json")
    parser.add_argument("--md", help="write the comment here (empty file: nothing to say)")
    parser.add_argument("--json", dest="json_out", help="write the result here instead of stdout")
    parser.add_argument("--offline", action="store_true", help="skip the lookups on GitHub")
    args = parser.parse_args()

    with open(args.issue, encoding="utf-8") as handle:
        issue = json.load(handle)
    author = (issue.get("user") or {}).get("login") or "ghost"

    form, answers = which_form(issue.get("body") or "")
    problems, notes = [], []
    if form == "contribution":
        try:
            with open(args.categories, encoding="utf-8") as handle:
                categories = [entry["id"] for entry in json.load(handle)]
        except (OSError, ValueError, KeyError, TypeError):
            categories = []
        github = GitHub(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"), args.offline)
        problems, notes = check_contribution(answers, categories, github)
    elif form == "request":
        problems, notes = check_request(answers)

    result = json.dumps({"form": form, "problems": problems, "notes": notes}, indent=2)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as handle:
            handle.write(result + "\n")
    else:
        print(result)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as handle:
            handle.write(comment(author, problems, notes) if form else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())

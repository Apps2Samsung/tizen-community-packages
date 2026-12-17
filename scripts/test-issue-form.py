#!/usr/bin/env python3
"""scripts/check-issue-form.py against issue bodies as the two forms produce them: a complete
form passes, each kind of gap is named, and an issue that came from neither form is left alone.
Runs with --offline, so nothing is looked up on GitHub.

Usage: python3 -I scripts/test-issue-form.py
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "check-issue-form.py")
CATEGORIES = os.path.join(HERE, "..", "data", "categories.json")

CHECKS = [
    "The app is open source, or closed source with explicit permission to redistribute it",
    "I'm the author, or the repository grants redistribution",
    "Closed source only: it isn't derived from GPL/LGPL/AGPL code (tick this for open-source apps too)",
    "It ships no content sources by default (no built-in playlists, scrapers or torrent indexers)",
    "If it's a fork or based on other code: upstream is credited and its license is kept",
    "Virus/malware-free to the best of my knowledge",
    "Tested on a real Tizen device or emulator",
    "This app is for adults only (18+), and will be hidden in Apps2Samsung until the user opts in",
]
GOOD = {
    "🧩 App name": "My Player",
    "📝 Description": "Plays your own media library.",
    "🏷️ Category": "media",
    "🔗 Repository (owner/repo)": "someone/my-player",
    "📦 Source type": "release",
    "🔓 Source code": "Open source (code is in the repository)",
    "🔄 Self-updating": "No",
    "💶 Pricing": "Free",
    "🧱 Output filename": "MyPlayer.wgt",
    "🌿 Branch": "main",
    "🌐 Direct URL": "_No response_",
    "📁 Project path": "_No response_",
    "⚙️ Build extras / multiple .wgt files (optional)": "_No response_",
    "🧾 License": "MIT",
    "🧪 Confirmations": "\n".join(f"- [{'x' if i < 7 else ' '}] {label}" for i, label in enumerate(CHECKS)),
    "💬 Notes (optional)": "_No response_",
}
REQUEST = {
    "🧩 App name": "Fireplace",
    "📝 Description": "A fireplace video for the TV.",
    "🔗 Source or homepage": "https://github.com/someone/fireplace",
    "📋 License (if known)": "_No response_",
    "💡 Additional info (optional)": "_No response_",
    "✅ Before submitting": "- [x] This isn't a commercial streaming app, a modded build, an app with built-in unlicensed content, or a rebrand of someone else's project.",
}


def body(fields, **changes):
    fields = dict(fields)
    for label, value in changes.items():
        key = next(k for k in fields if label in k)
        fields[key] = value
    return "\n\n".join(f"### {label}\n\n{value}" for label, value in fields.items())


def check(text):
    with tempfile.TemporaryDirectory() as tmp:
        issue, md = os.path.join(tmp, "issue.json"), os.path.join(tmp, "comment.md")
        with open(issue, "w", encoding="utf-8") as fh:
            json.dump({"number": 1, "user": {"login": "someone"}, "body": text}, fh)
        out = subprocess.run([sys.executable, "-I", SCRIPT, "--issue", issue, "--categories", CATEGORIES,
                              "--md", md, "--offline"], check=True, stdout=subprocess.PIPE).stdout.decode()
        with open(md, encoding="utf-8") as fh:
            return json.loads(out), fh.read()


failures = []


def expect(what, text, form, problems, notes=()):
    """problems / notes: the field each expected line starts with, in order."""
    result, md = check(text)
    got = (result["form"], [p.split("**")[1] for p in result["problems"]], [n.split("**")[1] for n in result["notes"]])
    want = (form, list(problems), list(notes))
    marked = md.startswith("<!-- form-check -->")
    if got != want or marked != bool(problems or notes) or ("will not be reviewed" in md) != bool(problems):
        failures.append(f"{what}: expected {want}, got {got}; comment:\n{md}")


expect("complete contribution", body(GOOD), "contribution", [])
expect("repository as a link", body(GOOD, Repository="https://github.com/someone/my-player"), "contribution", [])
expect("repository that is no owner/repo", body(GOOD, Repository="My Player"), "contribution", ["Repository"])
expect("placeholders left in", body(GOOD, **{"App name": "<App Name>", "Output filename": "my player"}),
       "contribution", ["App name", "Output filename"])
expect("release without a branch", body(GOOD, Branch="_No response_"), "contribution", ["Branch"])
expect("direct without a url", body(GOOD, **{"Source type": "direct", "Branch": "_No response_"}), "contribution", ["Direct URL"])
expect("direct with a url", body(GOOD, **{"Source type": "direct", "Branch": "_No response_", "Direct URL": "https://example.org/a.wgt"}),
       "contribution", [])
expect("description with a pipe", body(GOOD, Description="Plays | everything"), "contribution", ["Description"])
expect("closed source without a link", body(GOOD, **{"Source code": "Closed source (prebuilt only; I grant or link redistribution permission)",
                                                      "License": "closed source"}), "contribution", ["License"])
expect("required confirmation unticked", body(GOOD, Confirmations=GOOD["🧪 Confirmations"].replace("- [x] Virus", "- [ ] Virus")),
       "contribution", ["Confirmations"])
expect("everything ticked, 18+ too", body(GOOD, Confirmations=GOOD["🧪 Confirmations"].replace("[ ]", "[x]")),
       "contribution", [], ["Confirmations"])
expect("suggested category", body(GOOD, Category="Karaoke"), "contribution", [], ["Category"])
expect("category in another case", body(GOOD, Category="Media"), "contribution", [])
expect("a ### line typed into the notes", body(GOOD, Notes="### 🌿 Branch\n\nnone") , "contribution", [])
expect("complete request", body(REQUEST), "request", [])
expect("request without a link or a tick", body(REQUEST, **{"Source or homepage": "the store", "Before submitting": REQUEST["✅ Before submitting"].replace("[x]", "[ ]")}),
       "request", ["Source or homepage", "Before submitting"])
expect("not a form", "The sync has not run since yesterday.\n\n### Details\n\nnone", None, [])
expect("empty body", "", None, [])

if failures:
    print("\n\n".join(failures))
    sys.exit(1)
print("OK")

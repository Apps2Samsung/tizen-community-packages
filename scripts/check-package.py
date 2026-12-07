#!/usr/bin/env python3
"""Tell which files are not Tizen packages.

A package is a zip with its manifest at the root: config.xml for a web app,
tizen-manifest.xml for a native one. It goes by what the file holds, not by
its extension (Kodi-Samsung.wgt is a native package and installs fine).
Anything else cannot be installed on a TV and must not ship: an Android APK
picked up as the first asset of a release (discussion #362), a zip wrapping
the real package, an HTML error page saved under a .wgt name.

Usage:
  check-package.py FILE...
      Prints one line per file that is not a package: "<file>\t<reason>".
      Prints nothing when every file is one. Exit code 0 either way.

Standard library only. Only the zip's list of names is read; nothing is
extracted or executed.
"""
import os
import sys
import zipfile

MANIFESTS = ("config.xml", "tizen-manifest.xml")


def reason(path):
    """None when path is a package, else why it is not."""
    if not os.path.isfile(path):
        return "the file is not there"
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except (zipfile.BadZipFile, OSError):
        return "it is not a zip archive"
    if any(name in MANIFESTS for name in names):
        return None
    if any(name.lower().endswith((".wgt", ".tpk")) for name in names):
        return 'it is a zip wrapping a .wgt/.tpk, set "extract" in the package manifest'
    if "AndroidManifest.xml" in names:
        return "it is an Android APK, pick the Tizen file with assets[].match in the package manifest"
    return "it has no config.xml or tizen-manifest.xml at its root"


def main():
    if len(sys.argv) < 2:
        print("usage: check-package.py FILE...", file=sys.stderr)
        return 2
    for path in sys.argv[1:]:
        why = reason(path)
        if why:
            print(f"{path}\t{why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# 📚 The official catalog: format v1

The **official catalog** is the list of community apps this repository builds, scans and ships. Apps2Samsung
and TV-Store read it. This page is for **other tools** that want to list or install the same apps, such as a
launcher on the TV, a phone app or a small installer: read what is described here and you don't have to
reverse-engineer anything, and a breaking change is announced before it happens.

This page is the normative spec. The schema is [`spec/catalog.schema.json`](../spec/catalog.schema.json), and a
small example that uses every field is [`spec/catalog-example.json`](../spec/catalog-example.json). The words
*must*, *must not* and *should* are used in their usual spec sense.

---

## Where to get it

| URL | What it is |
|-----|------------|
| `https://apps2samsung.com/catalog/resolved.json.signed` | The **signed snapshot**: per file the download URL, size, SHA-256 and ids, plus a copy of the catalog. Signed with the official key below. |
| `https://apps2samsung.com/catalog/resolved.json` | The same snapshot without the signature line, for people to read. |
| `catalog_url` in the snapshot | The **`catalog.json`** of the bundle the snapshot describes: names, descriptions, categories, flags, removed apps. |
| `https://github.com/Apps2Samsung/tizen-community-packages/releases/latest/download/catalog.json` | The `catalog.json` of the newest bundle, when you only want the list. |

A client that installs apps should do this:

1. Fetch `resolved.json.signed` and check it (see [The signed snapshot](#the-signed-snapshot)).
2. Take the provider with `id` `tizen-community`. Its `releases[0]` is the current bundle.
3. Fetch that release's `catalog_url` over HTTPS. A device that can't check HTTPS certificates (a TV) uses
   the copy in the provider's `catalog` instead, because the signature covers it.
4. Match each `apps[].file` in the catalog to the asset with the same `name`. Download it from its
   `browser_download_url` and install it **only when its bytes hash to `digest`**.

Reading `catalog_url` from the snapshot, rather than the `latest` link, keeps the catalog and the hashes
from the same bundle.

A client that does not use the snapshot reads `catalog.json` alone: every entry says where its file is and
what it hashes to (see [Where the files are](#where-the-files-are)). **Do not list the assets of the
release** to find the packages: a release does not have to hold every file of its bundle.

The newest bundle is the `community-N` release with the highest `N`, which is also the one GitHub marks as
`latest`. **Do not take the first entry of GitHub's release listing** (`/releases`) for it: that listing is
not in bundle order (it had `community-999` before `community-1001`).

## `catalog.json`

```json
{
  "schemaVersion": 1,
  "categories": { "media": "Media servers & players", "games": "Games & emulators", "other": "Other" },
  "category_colors": { "media": "#2B59FF", "games": "#7048E8", "other": "#868E96" },
  "apps": [
    {
      "file": "RetroGame.tpk",
      "name": "Retro Game",
      "description": "One line about the app.",
      "category": "games",
      "group": "Retro Game",
      "variant": "Tizen 6 and later",
      "repo": "example-owner/retro-game",
      "host": "github",
      "app_id": "org.example.retrogame",
      "package_id": "org.example.retrogame",
      "required_version": "6.0",
      "version": "2.0.1",
      "added": "2026-09-14",
      "download_url": "https://github.com/Apps2Samsung/tizen-community-packages/releases/download/community-941/RetroGame.tpk",
      "size": 19922944,
      "sha256": "5d0e5f2c1f1a4f6f9a3f0a7c2b9d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d"
    }
  ],
  "removed": [
    {
      "name": "Gone App",
      "repo": "example-owner/gone-app",
      "host": "github",
      "category": "media",
      "reason": "upstream-gone",
      "files": ["GoneApp.wgt"],
      "since": "2026-11-01"
    }
  ]
}
```

### Top level

| Field | Meaning |
|-------|---------|
| `schemaVersion` | `1`. See [Versioning](#versioning). |
| `license` | `CC-BY-SA-4.0`: the licence of the catalog data. See [Licence and attribution](#licence-and-attribution). |
| `attribution` | `name` and `url`: how to credit the catalog. Keep both fields in any copy you publish. |
| `categories` | Category id to English display name. **The key order is the display order.** Always contains `other`. |
| `category_colors` | Category id to tile colour, `#RRGGBB`. |
| `plugins[]` | The plugins this catalog vouches for: `id` and `url` (see [Plugins](#plugins)). |
| `apps[]` | One entry **per shipped file**, sorted by file name. Several files can be one app (see `group`). |
| `removed[]` | Apps that left the catalog. Never installable; listed so a client can tell a user who still has one why it gets no more updates. |

### `apps[]`

| Field | Always there | Meaning |
|-------|:------------:|---------|
| `file` | ✅ | The file name in the release, ending in `.wgt` (web app) or `.tpk` (native app). Unique within `apps`. Matches `assets[].name` in the snapshot. |
| `name`, `description` | ✅ | Shown to users. English, one line. |
| `category` | ✅ | A key of `categories`. |
| `group` | ✅ | Files with the same non-null `group` are **one app**, offered as variants. `null` (or absent) means the file is an app on its own. |
| `variant` | ✅ | Label of this file within its group, e.g. `Tizen 6 and later`. |
| `repo`, `host` | ✅ | Where the app's source or releases live: `owner/name` on `github` (github.com) or `gitlab` (gitlab.com). Link users there for support. |
| `version` | | The version in the package's own `config.xml` / `tizen-manifest.xml`: what the TV reports once it is installed. Compare it with the installed version to offer an update. |
| `app_id`, `package_id` | | The ids in the package's manifest. Match installed apps on these. A `.wgt` has a 10-character package id (`AbCdE12345`), a `.tpk` a reverse-DNS one. |
| `required_version` | | The lowest Tizen version the package installs on (`required_version` of a `.wgt`, `api-version` of a `.tpk`). Don't offer it to an older TV: the install fails with error 118. |
| `download_url`, `size`, `sha256` | ✅ (bundles since December 2026) | Where the file is, its size in bytes and its SHA-256 (64 lowercase hex). See [Where the files are](#where-the-files-are). |
| `added` | | The date (UTC, `YYYY-MM-DD`) the app was added to this catalog. See [Newest apps](#newest-apps). |
| `adult` | | `true` for 18+ content. **Hide it until the user opts in.** Absent means false. |
| `flags` | | Any of `root` (gains root and runs a service from boot; the user must then set Developer Mode's Host PC IP to `127.0.0.1`), `closed-source` (the source is not public; the author allows this catalog to ship it), `self-updating` (downloads and runs newer code after install, outside this catalog and its scan), `paid` (stops working, or loses its main features, without payment; a trial may come first) and `freemium` (the main job stays free forever; paying unlocks extras or raises limits). `paid` and `freemium` never come together, and an entry with neither is free. Show them to the user before install. |
| `cert_level` | | `partner`: the app only works when signed with a Samsung **Partner** certificate. Absent means a Public certificate is enough. |
| `preview_image` | | HTTPS URL of a 16:9 screenshot. |
| `user_settings` | | Values the user fills in before install, which are written into the package before it is signed. The shape is `user_settings` in [`packages.schema.json`](../packages.schema.json) and is explained in [User settings](../packages/README.md#%EF%B8%8F-user-settings). |
| `moved_to` | | `{ "url", "fingerprint" }`: the app now lives in an [independent repository](repositories.md#moving-an-app-out-of-the-official-catalog). Offer users who have it installed to add that repository. |
| `beta` | | A beta of this file, see [Beta versions](#beta-versions). |

`version`, `app_id`, `package_id` and `required_version` are read from the package itself. They are
left out, never empty, when the package doesn't carry them.

### Newest apps

`added` is the day the app's manifest was merged into this repository. It never changes afterwards: not
when the app gets an update, not when its files are renamed, and not when it is disabled for a while and
comes back. To show the newest apps, sort on it, newest first.

- Every file of one manifest has the same date, so a new variant of an old app is not new. Files of one
  `group` can still come from different manifests: **take the earliest `added` of the group**.
- An entry without `added` (bundles before December 2026, or a build without the git history) is not new.
  Sort it last.
- `download_url` is not a substitute. The release in it says when the file last **changed**, which is what
  to sort on for "recently updated": the higher the number in `community-<number>`, the later.

### Beta versions

When an app has a prerelease with a higher version than its stable release, the bundle carries that
prerelease too and the file's entry says so. For an app that is built from source it is a build of the
branch its developer named as the beta.

```json
{
  "file": "ExamplePlayer.wgt",
  "version": "1.2.0",
  "beta": {
    "file": "ExamplePlayer.wgt.beta",
    "sha256": "3f1b6c0e9d2a4b7c8e5f60718293a4b5c6d7e8f9012a3b4c5d6e7f8091a2b3c4",
    "version": "1.3.0",
    "app_id": "ExmplPlyr0.ExamplePlayer",
    "package_id": "ExmplPlyr0",
    "required_version": "5.5"
  }
}
```

| Field | Always there | Meaning |
|-------|:------------:|---------|
| `file` | ✅ | The beta's file name in the release: always the entry's `file` plus `.beta`. It is a normal `.wgt` / `.tpk` package under another name, and it is **not** listed in `apps`. |
| `sha256` | ✅ | SHA-256 of the beta file, 64 lowercase hex. Install it only when its bytes hash to this. |
| `download_url`, `size` | ✅ (bundles since December 2026) | Where the beta file is and its size in bytes, as on the entry. |
| `version` | ✅ | The version in the beta package. Always higher than the entry's `version`. |
| `app_id`, `package_id`, `required_version` | | As on the entry, read from the beta package itself. The ids are normally the stable file's, so the beta installs over the stable version and back. |

A client **must not** offer a beta unless the user asked for beta versions, and the stable file stays the
default choice. Everything else on the entry (name, flags, `cert_level`, `user_settings`) applies to the
beta as well. The block is gone again as soon as a stable release catches up with the prerelease.

The name does not end in `.wgt` or `.tpk` on purpose: a client that lists the release's package files by
extension never sees a beta it does not know about. Save it under a package extension before installing
when your tooling needs one.

### Where the files are

Every entry in `apps`, and every `beta` block, names the release asset that holds its file:

| Field | Meaning |
|-------|---------|
| `download_url` | `https://github.com/Apps2Samsung/tizen-community-packages/releases/download/<tag>/<file>`. The tag is the release the file was **uploaded to**, which is the bundle's own release only when the file changed in that bundle. |
| `size` | The file's size in bytes. |
| `sha256` | SHA-256 of the file, 64 lowercase hex. Install the file only when its bytes hash to this. |

A bundle is the set of files its `catalog.json` lists, not the set of assets of its GitHub release. The
sync runs in one of two modes, and a client must work with both:

- **full**: the release holds every file of the bundle, and every `download_url` points into it.
- **delta**: the release holds only the files that were built or downloaded for it, next to `catalog.json`
  and the scan report. A file that did not change keeps the `download_url` it already had, in the older
  release it was uploaded to. Such a release can have very few package files, or none at all when only
  descriptions changed.

So a file is found through `catalog.json` (or through the snapshot, which is built from it), never by
listing a release's assets. A release that a current `catalog.json` points into is not deleted.

Older releases are removed: one that is more than 30 days old and that no `catalog.json` of the last 30 days
points into goes away, with its files. So **do not store a `download_url`** in your own list or app: read it
from the current catalog each time, or it will stop working.

The snapshot's `assets[]` always lists every file of the bundle, in either mode: Apps2Samsung fills it from
these fields, so a client that follows [Where to get it](#where-to-get-it) needs no change.

### `removed[]`

| Field | Always there | Meaning |
|-------|:------------:|---------|
| `name`, `repo`, `host`, `category` | ✅ | As in `apps`. `name` is the group's name when the app had several files. |
| `reason` | ✅ | `unlicensed-content`, `unlicensed-service`, `unlicensed-game-data`, `takedown`, `superseded` or `upstream-gone`. The meanings are in [packages/README.md](../packages/README.md). Show your own text for each one. |
| `note` | | One neutral line of detail, English. |
| `files` | ✅ | The file names the app had. |
| `since` | ✅ | The date (UTC, `YYYY-MM-DD`) the app was first listed as removed. |
| `package_ids`, `app_ids` | | The ids its files had. Use them to recognise an installed copy. |

Don't link to a removed app's source or offer a way to install it.

## Plugins

A plugin gives one category a space of its own in TV-Store and Apps2Samsung: a card, and behind it
that category's apps in the plugin's own colours and words. The plugin is described by its maker in
one JSON file, kept at the maker's own address. `plugins[]` only says which plugins this catalog
vouches for:

| Field | Meaning |
|-------|---------|
| `id` | The plugin's id, 2 to 32 of `a-z 0-9 -`. The file at `url` must carry the same id, or a client ignores it. |
| `url` | The https address of the plugin's file. Its maker changes that file without a catalog release. |

Asking for a plugin to be listed: the [List a plugin](https://github.com/Apps2Samsung/tizen-community-packages/issues/new?template=list-plugin.yml) form, or a pull request that adds the entry. A maker starts from the [plugin template](https://github.com/Apps2Samsung/plugin-template).

The list is `data/plugins.json`. The file format, and what a plugin's own script may do, is in
TV-Store's `docs/plugins.md`. A client offers a listed plugin switched on and lets the user turn it
off; a client that knows no plugins shows the category as any other.

`plugins/tizenforge.json` in this repository is the first plugin's file, kept here until its
maker hosts it; then only the `url` in `data/plugins.json` changes.

## Unknown fields and values

The catalog grows without a new `schemaVersion` (see [Versioning](#versioning)), so a client **must not**
break on something it doesn't know:

| What | What a client does |
|------|--------------------|
| A field it doesn't know | Ignore it. |
| A `category` that is not in `categories`, or not one it knows | Show the app under `other`. A client with its own translations uses the English name from `categories` for an id it has no translation for. |
| A category without a `category_colors` entry | Use its own default colour. |
| A missing `categories`, `category_colors`, `plugins` or `removed` | Treat it as empty (older releases don't have them). |
| `plugins` when it doesn't support plugins | Ignore it. The apps of a plugin's category stay ordinary apps of that category. |
| A `flags` value it doesn't know | Ignore it, or show it as a plain label. |
| A `reason` it doesn't know | Show a generic "removed from the catalog" text. |
| A `cert_level` other than `partner` | Treat it as a Public certificate. |
| `adult` anything but `true` | Not adult. |
| `user_settings` it can't apply | Offer the file only when every field has `"required": false` (it then works with its defaults), otherwise leave it out or point the user to Apps2Samsung. |
| `moved_to` when it doesn't support independent repositories | Ignore it. The app stays installable from this catalog until it is retired. |
| `beta` when it doesn't offer beta versions | Ignore it, and the `*.beta` files in the release with it. |

## The signed snapshot

Apps2Samsung's [catalog snapshot workflow](https://github.com/Apps2Samsung/Apps2Samsung/blob/main/.github/workflows/catalog-snapshot.yml)
resolves the current bundle every 30 minutes and publishes `resolved.json.signed`: the GitHub releases already
looked up, with the SHA-256 of every file. A client then needs no GitHub API calls, and a device without working
HTTPS can still trust what it installs.

### Envelope and key

The envelope is the one [independent repositories](repositories.md#the-signed-envelope) use:

```
<base64 RSA-SHA256 signature of everything after the first newline>\n
<resolved.json, byte for byte>
```

The public key is [`spec/official-catalog.pem`](../spec/official-catalog.pem) (RSA, 3072 bits), the same key
TV-Store has built in. Its fingerprint (SHA-256 of the DER public key, as in
[Key fingerprint](repositories.md#key-fingerprint)) is:

```
b4def3a962e321e60663a96f6c31b21e29151dca4caf1e223193b9a005c0cbd6
```

Build the key into your client. **Never trust a key you download at run time.** A new key will be announced
here well before it is used.

```sh
head -1 resolved.json.signed | base64 -d > sig
tail -n +2 resolved.json.signed > payload
openssl dgst -sha256 -verify spec/official-catalog.pem -signature sig payload
```

### What a client checks

- The signature verifies over the payload.
- `schemaVersion` is `1`.
- `generatedAt` is at most 1 hour in the future and at most **7 days** old (TV-Store's limit).
- `generatedAt` is not older than the last snapshot the client accepted (no rollback).

The snapshot is republished when anything in it changes, and at least every 12 hours when nothing does, so a
client that sees one older than a day has a stale copy. Don't fetch it more often than every 30 minutes: it
doesn't change faster.

### Fields

| Field | Meaning |
|-------|---------|
| `schemaVersion` | `1`. Same rules as the catalog's. |
| `generatedAt` | When the snapshot was made, ISO 8601 with a time zone. |
| `providers[]` | The sources Apps2Samsung lists. **This spec covers the one with `id` `tizen-community`.** The others are apps Apps2Samsung lists from their developers' own releases; which ones are there is up to Apps2Samsung. |
| `providers[].releases[0]` | The current bundle: `tag_name` (`community-<number>`), `published_at`, `assets[]` and `catalog_url`. |
| `providers[].catalog` | A copy of that bundle's `catalog.json`. |
| `assets[].name` | The file name; matches `apps[].file`. |
| `assets[].browser_download_url` | Where to download it (HTTPS, github.com): the catalog's `download_url`, so not always a file of the release `tag_name` names. |
| `assets[].size` | Bytes. |
| `assets[].digest` | `sha256:<64 lowercase hex>` of the file. |
| `assets[].package_version`, `app_id`, `package_id`, `required_version` | As `version`, `app_id`, `package_id` and `required_version` in the catalog. |
| `assets[].icon` + `icon_digest` | The app's icon on apps2samsung.com and its `sha256:` hash. Both or neither. |

The embedded `catalog` is Apps2Samsung's reading of `catalog.json`, not the file byte for byte: fields that are
`null` are left out, a few fields of its own are added (ignore them), and **a field Apps2Samsung doesn't know yet
is missing** until Apps2Samsung supports it. When you can use HTTPS, read `catalog_url`.

## How often it changes

The bundle is rebuilt when an app has a new release (checked every two hours) and when a change to an app is
merged here. Each
rebuild is a new GitHub release, `community-<number>`, with `catalog.json`, the scan report and the package
files: all of them in full mode, the ones that changed in delta mode (see
[Where the files are](#where-the-files-are)).
The snapshot follows within 30 minutes. A file name can stay the same across bundles while its content changes:
compare `version` or `digest`, not the name.

## Licence and attribution

The catalog data is licensed under **[Creative Commons Attribution-ShareAlike 4.0](../LICENSE-DATA)**
(CC BY-SA 4.0). The data is everything that describes the apps: the manifests in `packages/`, the files in
`data/`, every `catalog.json`, and the copy of the catalog inside the snapshot. The scripts and workflows of
this repository stay under the [MIT License](../LICENSE). Each app keeps the licence its author gave it.

You may use the catalog in your own tool, free or paid, open or closed, when you do these two things:

1. **Credit it where your users see it.** Show the line below, with the link, on the screen that lists the
   apps or on your About screen, and put it in your README or store listing:

   > App catalog by [Apps2Samsung community packages](https://github.com/Apps2Samsung/tizen-community-packages), CC BY-SA 4.0

   The same name and link are in the `attribution` field of every `catalog.json`.
2. **Share your version of the catalog under the same licence.** If you publish a changed copy (another
   format, other field names, translated descriptions, your own apps added to ours), that copy is CC BY-SA
   4.0 too, says that it was changed, and keeps the credit. This covers the catalog you publish, not the
   code of your tool.

Reading the catalog from the URLs in [Where to get it](#where-to-get-it) every time, instead of publishing
your own copy, needs only the credit.

Also send your users to **each app's own repository** for help with that app.

Catalog data published before 15 December 2026 was under the MIT License, which asks you to keep the
copyright notice (`Copyright (c) 2025 Patrick Stel`) and the licence text with every copy. That still
holds for copies taken then.

## Versioning

`schemaVersion` is the format's major version: **1** today, for both `catalog.json` and the snapshot.

**Not breaking, no new version:** a new optional field; a new category; a new `flags`, `reason` or `cert_level`
value; more or fewer apps. The rules in [Unknown fields and values](#unknown-fields-and-values) are what make
these safe, so a client must follow them.

**Breaking, a new version:** a field removed or renamed, a field's type or meaning changed, or a change that
makes one of those rules unsafe.

A breaking change is announced in an issue on this repository **at least 30 days** before it ships, so a client
that is kept up to date never sees a version it doesn't know. One that does should tell the user to update it.
It may keep working with the fields it understands in the meantime, but it must still check the signature and
every file's hash.

## Not part of the format

These are internal and change without notice. Don't build on them:

- the manifests in [`packages/`](../packages/), [`packages.schema.json`](../packages.schema.json),
  `repos-build.json`, `repos-sync.json` and [`data/categories.json`](../data/categories.json) (read
  `categories` from `catalog.json` instead);
- `.github/state/` and the tables in the README;
- `scan.json` and `scan-report.md` in each release: they are for people, not a stable format;
- release names and bodies, and anything in `resolved.json` this page doesn't describe.

## Using it in your own tool

You are welcome to. Please:

- **Send users to the app's own repository** (`repo` on `host`) for help with an app. Problems with the catalog
  itself go to [this repository's issues](https://github.com/Apps2Samsung/tizen-community-packages/issues).
- **Credit the catalog**: say the apps come from the Apps2Samsung community catalog and link to
  [this repository](https://github.com/Apps2Samsung/tizen-community-packages).
- **Download from the release URLs** instead of re-hosting the files. Closed-source apps are here because their
  authors allow this catalog to ship them, not every copy of it.
- **Respect the labels**: hide `adult` apps until the user opts in, show `flags` before install, don't offer
  `removed` apps, and don't install a file whose hash doesn't match.

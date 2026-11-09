# Preloaded extensions for MultiFox

Vetted 2026-11-09. Every bundled file was downloaded from the official
Mozilla Add-ons (AMO) file URL or the Google Chrome Web Store update
service, and validated with
`src.services.browser.extensions.validate_upload` before being accepted.
SHA-256 hashes in `preloaded.json` are the hashes of the files as
downloaded (Firefox hashes also match the AMO API exactly).

Total bundle: **20 files, 47,303,955 bytes (~45.1 MiB)** — well under the
~100 MB budget. Nothing here is enabled by default: every entry has
`default_enabled: false`; the user opts in per profile.

## Redistribution rule

* **Bundled** — only extensions whose licence permits redistribution
  (GPL / LGPL / AGPL / MPL / MIT / Apache-2.0). The file ships in this
  directory and installs straight from disk.
* **Download-on-demand** (`fetchable: true`) — licence permits
  redistribution, but the file is too big to bundle (LocalCDN, 30 MB).
  At enable time MultiFox fetches it from the official store URL, checks
  its SHA-256 against the manifest, and runs the same validation as an
  upload. Nothing is fetched from anywhere except `addons.mozilla.org`
  and Google's update service (`update.googleapis.com` /
  `clients2.google.com` — same service, two hostnames).
* **Store link only** (`bundled: false`, `fetchable: false`) — MultiFox
  cannot ship or fetch the file, so the UI shows the official store link
  and the user installs it from the store themselves. Reasons are per
  entry below.
* **Excluded** — not in `preloaded.json` at all. Reasons below.

## Bundled extensions

Permissions are the union of the manifest's `permissions` and
`host_permissions`, as declared by the extension itself. Broad
permissions (`<all_urls>`, `webRequestBlocking`, `cookies`) are normal
for blockers — they are only a red flag together with closed source or a
data-selling history, and every bundled extension below is open source
with no data-selling history.

### Firefox (Camoufox engine) — 12 files

| Extension | Version | Licence | Permissions (summary) | Verdict |
|---|---|---|---|---|
| uBlock Origin | 1.76.0 | GPL-3.0 | `<all_urls>`, `webRequest`, `webRequestBlocking`, `privacy`, `dns`, `tabs`, `storage` | **Bundled.** The reference blocker. Full MV2 build — Firefox only. |
| Privacy Badger | 2026.9.15 | GPL-3.0-or-later | `<all_urls>`, `webRequest`, `webRequestBlocking`, `privacy`, `tabs`, `storage` + ~250 `google.*` host patterns | **Bundled.** EFF, no data collection (store disclosure: no user data collected/used). |
| Dark Reader | 4.9.135 | MIT | `<all_urls>`, `alarms`, `contextMenus`, `storage`, `tabs`, `theme` | **Bundled.** Processes everything locally; look-alike listings exist — this is the Dark Reader Ltd build. |
| SponsorBlock for YouTube - Skip Sponsorships | 6.1.7 | GPL-3.0-or-later | `storage`, `scripting`, `unlimitedStorage`, `https://*.youtube.com/*`, `https://sponsor.ajay.app/*` | **Bundled.** Narrowest permissions in the set; contacts only YouTube + its own API. |
| Return YouTube Dislike | 4.1.7 | GPL-3.0-only | `activeTab`, `storage`, `identity`, `*://*.youtube.com/*`, `*://returnyoutubedislikeapi.com/*` | **Bundled.** Core dislike count is free; some features are Patreon-gated since 4.1.4 — the bundled build is the free core. |
| Vimium C - All by Keyboard | 2.12.3 | Apache-2.0 | `<all_urls>`, `clipboardRead`, `clipboardWrite`, `history`, `tabs`, `storage` | **Bundled.** The actively maintained Vimium fork (original Vimium is MIT; Vimium C is now Apache-2.0). |
| NoScript Security Suite | 13.6.37 | GPL-2.0-only | `<all_urls>`, `webRequest`, `webRequestBlocking`, `webRequestFilterResponse`, `scripting`, `dns`, `tabs` | **Bundled.** Breaks many sites by default — advanced users only. |
| Decentraleyes | 3.0.2 | MPL-2.0 | `*://*/*`, `webRequest`, `webRequestBlocking`, `privacy`, `tabs`, `storage` | **Bundled.** Recommended by Mozilla; serves CDN libraries locally. |
| ClearURLs | 1.27.3 | LGPL-3.0-only | `<all_urls>`, `webRequest`, `webRequestBlocking`, `downloads`, `tabs`, `storage` + many `google.*`/`yandex.*` hosts | **Bundled.** Firefox only (see excluded). |
| SingleFile | 1.36.0 | AGPL-3.0 | `<all_urls>`, `downloads`, `identity`, `menus`, `storage`, `tabs` | **Bundled.** AGPL permits redistribution; the file is shipped unmodified with its source link in the manifest. |
| Cookie AutoDelete | 3.8.2 | MIT | `<all_urls>`, `cookies`, `browsingData`, `contextualIdentities`, `tabs`, `storage` | **Bundled, Firefox only.** Unmaintained since Dec 2022 (MV2), but still works on Firefox. No official MV3 Chrome build exists — see excluded. |
| User-Agent Switcher and Manager | 0.7.2 | MPL-2.0 | `<all_urls>`, `webRequest`, `scripting`, `declarativeNetRequestWithHostAccess`, `storage` | **Bundled — with a warning.** Spoofing the UA fights the profile fingerprint MultiFox builds; enabling it can make a profile *more* detectable, not less. Use with care. |

### Chrome engine — 8 files

| Extension | Version | Licence | Permissions (summary) | Verdict |
|---|---|---|---|---|
| uBlock Origin Lite | 2026.1103.1743 | GPL-3.0 | `<all_urls>`, `declarativeNetRequest`, `scripting`, `storage`, `userScripts` | **Bundled.** The MV3 successor by Raymond Hill. Full uBlock Origin is gone from the Chrome Web Store (removed 2026-08-31 with all MV2 extensions) — Lite is the correct Chrome build. |
| Privacy Badger | 2026.9.15.2 | GPL-3.0-or-later | `<all_urls>`, `declarativeNetRequest`, `webRequest`, `privacy`, `tabs`, `storage` | **Bundled.** |
| Dark Reader | 4.9.135 | MIT | `*://*/*`, `alarms`, `fontSettings`, `scripting`, `storage` | **Bundled.** |
| SponsorBlock for YouTube - Skip Sponsorships | 6.1.6 | GPL-3.0-or-later | `https://*.youtube.com/*`, `https://sponsor.ajay.app/*`, `scripting`, `storage` | **Bundled.** |
| Return YouTube Dislike | 4.1.7 | GPL-3.0-only | `storage`, `*://*.youtube.com/*` | **Bundled.** |
| Vimium C - All by Keyboard | 2.12.2 | Apache-2.0 | `<all_urls>`, `clipboardRead`, `clipboardWrite`, `history`, `tabs`, `storage` | **Bundled.** |
| NoScript | 13.6.34 | GPL-2.0-only | `<all_urls>`, `webRequest`, `declarativeNetRequest`, `scripting`, `debugger`, `dns`, `tabs` | **Bundled.** |
| User-Agent Switcher and Manager | 0.7.2 | MPL-2.0 | `<all_urls>`, `webRequest`, `scripting`, `declarativeNetRequestWithHostAccess`, `storage` | **Bundled — same fingerprint warning as Firefox.** |

## Download-on-demand

| Extension | Version | Engine | Licence | Size | Verdict |
|---|---|---|---|---|---|
| LocalCDN | 2.6.87 | Firefox | MPL-2.0 | 30,262,217 bytes | **Fetchable.** Same job as Decentraleyes with a much larger local library; too big to bundle. SHA-256 recorded in the manifest and checked at download time. Source: `https://addons.mozilla.org/firefox/addon/localcdn-fork-of-decentraleyes/` |

## Store link only (in the manifest, not fetchable)

| Extension | Version | Engine | Licence | Reason |
|---|---|---|---|---|
| AdGuard AdBlocker | 5.5.3.52 (Chrome) / 5.5.3.5 (Firefox) | both | GPL-3.0 | **Cannot be installed through MultiFox at all.** Chrome: one ruleset file is 24 MB, over the 20 MB per-file install guard. Firefox: the unpacked archive is 78 MB, over the 50 MB install guard. The guards were deliberately not raised for one extension. Install from the store link. |
| Bitwarden Password Manager | 2026.10.2 | both | Bitwarden License Agreement (commercial) | **Licence forbids redistribution.** Since v2026.10.0 (Oct 2026) the store builds are commercially licensed; only the GitHub GPLv3 build is redistributable, and the store build is what the manifest links to. Install from the store link. Also 24–26 MB per engine. |

## Excluded (not in the manifest)

| Extension | Reason |
|---|---|
| uBlock Origin (full) for Chrome | Removed from the Chrome Web Store 2026-08-31 with all Manifest V2 extensions. Chrome users get uBlock Origin Lite instead. |
| Cookie AutoDelete for Chrome | MV2 build removed from the Chrome Web Store; the project is unmaintained and no official MV3 store build exists (only GitHub forks). Firefox build is bundled. |
| ClearURLs for Chrome | Manifest V2 only; removed from the Chrome Web Store and does not run on current Chrome. Firefox build is bundled. |
| Decentraleyes for Chrome | Chrome build is still the MV2 3.0.0 (Nov 2024) with no MV3 support; users report it silently fails on modern Chrome. Firefox build (3.0.2) is bundled. |
| LocalCDN for Chrome | The Chrome Web Store listing is an **unofficial** publication by a third party, not the author — the binary cannot be trusted. Firefox (official AMO) is download-on-demand. |
| "User Agent Switcher for Google Chrome™" | Proprietary, closed source, unknown data handling. Only the open-source (MPL-2.0) User-Agent Switcher and Manager by rynu.smith is bundled. |

## Sources

* Firefox files: `https://addons.mozilla.org/firefox/downloads/file/<file-id>/<slug>-<version>.xpi`
  (resolved through the official AMO API v5; hashes match the API exactly).
* Chrome files: Google's Omaha update endpoint
  `https://update.googleapis.com/service/update2/crx?response=redirect&acceptformat=crx2,crx3&prodversion=148.0&x=id%3D<extension-id>%26installsource%3Dondemand%26uc`
  (`clients2.google.com` is the same service under its other hostname;
  it is blocked by this VM's egress proxy, `update.googleapis.com` is
  not). Each downloaded `.crx` was confirmed to be the named extension
  by reading its own manifest.
* Licence and safety notes were checked against the projects' own pages
  and repos (gorhill/uBlock, EFForg/privacybadger, darkreader/darkreader,
  ajayyy/SponsorBlock, Anarios/return-youtube-dislike, gdh1995/vimium-c,
  hackademix/noscript, decentraleyes, ClearURLs, gildas-lormeau/SingleFile,
  Cookie-AutoDelete/Cookie-AutoDelete, ray-lothian/UserAgent-Switcher,
  nobody/LocalCDN, AdGuard, Bitwarden) on 2026-11-09.
* No extension in this list has a known malware or data-selling history.
  Two judgement calls are recorded, not hidden: blockers necessarily hold
  broad permissions (`<all_urls>` + request interception), which is safe
  here because the code is open and audited; and the User-Agent Switcher
  is the one entry that can actively harm a profile's fingerprint
  consistency (see the warning above).

<div align="center">
  <img src="src/assets/icon.png" width="112" alt="MultiFox logo" />
  <h1>MultiFox</h1>
  <p><strong>Free, open-source manager for anti-detect browser profiles</strong></p>
  <p>Per-profile device fingerprint, cookies and proxy · Two engines: Camoufox (Firefox) and Chrome · English and Vietnamese UI · REST API and MCP for automation</p>

  <p>
    <a href="https://github.com/Shakeelmaxud/multifox/actions/workflows/ci.yml"><img src="https://github.com/Shakeelmaxud/multifox/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="https://github.com/Shakeelmaxud/multifox/releases/latest"><img src="https://img.shields.io/github/v/release/Shakeelmaxud/multifox" alt="Release" /></a>
    <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey" alt="Windows | macOS | Linux" />
    <a href="LICENSE"><img src="https://img.shields.io/github/license/Shakeelmaxud/multifox" alt="MIT License" /></a>
  </p>

  <p>English · <a href="README.vi.md">Tiếng Việt</a></p>
  <p>
    <a href="#quick-start">Quick start</a> ·
    <a href="#features">Features</a> ·
    <a href="#rest-api">REST API</a> ·
    <a href="#mcp-let-ai-agents-drive-the-browser">MCP</a> ·
    <a href="#contributing">Contributing</a>
  </p>
</div>

![MultiFox](docs/images/en/main.png)

MultiFox manages anti-detect browser profiles: each profile is a separate identity with its own device fingerprint, cookies, proxy, timezone and locale. The default browser is [Camoufox](https://github.com/daijro/camoufox), a Firefox build that spoofs fingerprints at the engine level; a Chrome engine based on [fingerprint-chromium](https://github.com/adryfish/fingerprint-chromium) is also available. It is a self-hosted alternative, on your machine or a VPS, to paid anti-detect browsers such as GoLogin, GPM or MoreLogin.

## Support

MultiFox is free and open source. If it saves you time or money, star the repo and report bugs via [issues](https://github.com/Shakeelmaxud/multifox/issues) — that helps the project most.

## Contents

- [Support](#support)
- [Features](#features)
- [How MultiFox compares](#how-multifox-compares)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Download](#download)
- [Timezone, locale and Check IP](#timezone-locale-and-check-ip)
- [Server mode and web panel](#server-mode-and-web-panel)
- [MCP: let AI agents drive the browser](#mcp-let-ai-agents-drive-the-browser)
- [Chrome engine](#chrome-engine)
- [Cookies and fingerprints](#cookies-and-fingerprints)
- [Configuration](#configuration)
- [Licence (Pro)](#licence-pro)
- [Auto-update](#auto-update)
- [REST API](#rest-api)
- [Development](#development)
- [Contributing](#contributing)
- [Responsible use](#responsible-use)
- [License](#license)
- [Acknowledgements](#acknowledgements)

## Features

- **Persistent per-profile fingerprint.** The first launch generates a device (screen, GPU, CPU cores, fonts, canvas/audio noise) and stores it; later launches reuse the same device. Generate a new one on demand.
- **Two engines.** Camoufox (Firefox, default) or Chrome (fingerprint-chromium), chosen when the profile is created. The Chrome build is downloaded automatically when needed.
- **Sessions that stick.** History, cookies and logins live in the profile directory; the tabs that were open are reopened on the next launch.
- **Per-profile proxy**: HTTP/HTTPS/SOCKS4/SOCKS5, with or without auth, including the `host:port:user:pass` format, plus a proxy checker.
- **Timezone and locale** follow the exit IP or can be pinned per profile. **Check IP** compares the exit IP across Cloudflare, ipinfo and ip-api and warns about country/timezone mismatches and datacenter IPs.
- **Cookie export/import** as Cookie-Editor / EditThisCookie JSON (GoLogin, GPM, Multilogin, the Cookie-Editor extension) and Netscape `cookies.txt` (yt-dlp, curl, wget).
- **Profile export/import** as ZIP, with or without browser data, to move profiles between machines. The fingerprint always travels with the profile.
- **A profile table built for scanning**: every row shows the engine, the emulated device, the proxy (credentials hidden), timezone/locale and the state. States differ in shape as well as colour: a violet double-ruled stamp with the launch time means running, a grey rule means starting, a struck red stamp means the launch failed.
- **Filters and search**: filter by running, with/without proxy and Chrome engine (with counts); search by name, notes, tag or proxy.
- **Notes and tags**: each profile has free-text notes (max 2000 characters) and up to 10 tags; tags show on the row, click one to filter, and search matches name, notes and tags. Notes and tags can also be set through the API and MCP (`create_profile` / `update_profile`).
- **Leak test**: for a running profile, open a leak-test site (Pixelscan, IPHey) in its browser and show what the site itself reports — its signals, the site's own text and a screenshot. Results the site cannot read are shown as "Unreadable", never guessed.
- **Warm-up**: visit a set of sites in a running profile to build browsing history before real use; live progress shows the current site and how many sites are done.
- **Synchronizer**: mirror what you do in one running profile (the source) into other running profiles — input events sent through the API are forwarded live to the others; stopping the source stops the session. There is no in-app capture/viewer yet — input comes through the API only.
- **Automation (RPA)**: no-code templates of page steps (navigate, wait, click, type, press, scroll, screenshot, run JavaScript). 28 built-in templates ship with the app; create your own in the desktop app or web panel and read the run log after each run.
- **Extensions**: install a `.crx` (Chrome) or `.xpi` (Firefox) file per profile, enable/disable or remove it. The dialog warns before upload that an extension can read everything the profile does; changes apply on the next launch.
- **Preloaded extensions**: 25 vetted extensions (uBlock Origin, Bitwarden, SingleFile and more) listed in the extensions dialog, each with its own on/off toggle — off by default, you opt in. Bundled ones install from disk, others download from the official store, and a few are store-link only.
- **Proxy fail-safe**: if a profile's proxy is dead, unreachable, timed out or rejects the credentials, the profile is not launched at all — the launch fails with the exact reason instead of opening a broken browser.
- **Master-password vault**: set a master password and proxy/API secrets are stored encrypted (AES-256-GCM, argon2id) instead of plain text — see [Vault (master password)](#vault-master-password).
- **Licence (Pro)**: the free tier allows 5 profiles; a licence key unlocks unlimited profiles — see [Licence (Pro)](#licence-pro).
- **Auto-update**: on launch the app checks in the background for a newer release and shows an "Update available" notice; the installer downloads in the background and installs on restart. Updates are signed (Ed25519 + SHA-256) and verified before anything is installed — see [Auto-update](#auto-update).
- **Bulk actions**: launch, stop or delete many profiles at once.
- **MCP server** so AI agents (Claude, Cursor...) can launch profiles, browse, click, type and take screenshots.
- **Server mode + web panel** for VPS deployments: manage profiles and view their screens remotely, protected by a token.
- **REST API** with Swagger docs for scripting.
- **English** (default) and Vietnamese UI, switchable inside the app. Fonts are bundled, no network needed.

## How MultiFox compares

Prices and free tiers below are from comparison articles checked Sep–Oct 2026 and the ProfileDesk facts verified live on 2026-11-09 — treat competitor prices as ranges, not live quotes.

| | MultiFox | GoLogin | ProfileDesk |
|---|---|---|---|
| Free profiles | 5 | 3 | 15 (beta) |
| Open source | Yes (MIT) | No | No |
| Signed installer / updates | Yes (Ed25519 + SHA-256) | Yes (code-signed) | No (unsigned installer) |
| Ads in the free tier | None | — | Sponsored banners, which see your real IP |
| Browser engines | Camoufox + Chrome | Chromium-based | Chrome recommended |
| RPA templates built in | 28 | — | Included in free beta |
| API | REST + MCP | REST API | Local API |

What MultiFox adds that the others do not: an MCP server so AI agents can drive profiles, profile ZIP import/export, and a master-password vault with AES-256-GCM encryption. What it does not have yet: team/cloud sync (a "Coming Soon" button only) and an in-app synchronizer capture/viewer (input comes through the API).

## Requirements

- Python 3.10+
- Windows, macOS or Linux (CI tests all three)
- A few hundred MB of free disk space for Camoufox and the GeoIP database, plus ~140-190 MB for the Chrome engine if you use it

## Quick start

```bash
git clone https://github.com/Shakeelmaxud/multifox.git
cd multifox

python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # Linux/macOS

pip install -r requirements.txt
python -m camoufox fetch
```

`camoufox fetch` downloads the Camoufox browser (a few hundred MB) from the Camoufox GitHub releases. The first profile launch also downloads a GeoIP database (~50 MB).

Run the app:

```bash
python -m src.main
```

On Windows you can also double-click `run_multifox.bat`. The app opens the manager window and serves the API on `http://127.0.0.1:8000`; API docs are at `http://127.0.0.1:8000/docs`. Set `MULTIFOX_LANG=vi` for the Vietnamese UI.

## Download

**Windows (recommended):** download the latest `MultiFox-*-setup.exe` from [Releases](https://github.com/Shakeelmaxud/multifox/releases/latest), run it, and launch MultiFox. Updates after that arrive inside the app — signed and verified before anything is installed (see [Auto-update](#auto-update)).

**From source (Windows, macOS, Linux):** follow [Quick start](#quick-start) above — Python 3.10+, `pip install -r requirements.txt`, `python -m src.main`.

## Timezone, locale and Check IP

By default, every launch looks up the exit IP (through the profile's proxy) and sets the timezone, locale and geolocation from it, on both engines; Camoufox also reports that IP over WebRTC. Worth knowing:

- **The automatic locale is picked once per country and then kept.** The first launch from a country draws it weighted by how many people speak each language there (a French IP gives `fr-FR` roughly 60% of the time, `en-FR`, `es-FR`… otherwise), and the profile keeps that locale on every later launch until its proxy moves to another country. Pin the locale if you want a specific one. "New fingerprint" also forgets the kept locale.
- **GeoIP databases disagree.** Cloudflare may place an IP in one country and Google in another, and Camoufox may pick a same-offset timezone with a different name (a Vietnamese IP gets `Asia/Bangkok` rather than `Asia/Ho_Chi_Minh`).
- **Datacenter IPs get captchas** whatever the browser looks like. For Cloudflare-protected sites a residential or mobile proxy matters more than any other setting.

![Create profile dialog](docs/images/en/profile-dialog.png)

The profile dialog has **Timezone** (IANA name, e.g. `Asia/Ho_Chi_Minh`) and **Locale** (e.g. `vi-VN`) fields; blank means follow the IP. **Check IP** resolves the exit IP through the proxy, compares it with Cloudflare, ipinfo and ip-api, and warns about country or timezone mismatches, datacenter IPs and proxies that leave over different IPv4/IPv6 addresses. Run from a profile (API or MCP `check_profile_ip`), it also shows the locale that profile keeps.

## Server mode and web panel

No desktop window: API + web panel only, browsers run hidden. Suited to a VPS.

```bash
python -m src.server                     # http://127.0.0.1:8000
python -m src.server --host 0.0.0.0      # exposed: MULTIFOX_API_TOKEN is required
```

Open `http://<host>:8000/` for the **web panel**: the same profile table, filters and bulk actions as the desktop app; create, edit, launch and stop profiles, move cookies, and **view a profile's screen remotely**. Click on the screenshot and type to log in or solve a captcha even when the browser runs hidden on a server.

| Web panel | Remote screen view |
| --- | --- |
| ![Web panel](docs/images/en/panel.png) | ![Remote screen view](docs/images/en/panel-viewer.png) |

**Security:** when listening on anything but `127.0.0.1`, the server **refuses to start** without `MULTIFOX_API_TOKEN` (24+ characters). The panel, the REST API and MCP share that token.

```bash
# Generate a random token
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

On a VPS, put the server behind an HTTPS reverse proxy (Caddy, Nginx) so the token is never sent in clear text. On a display-less Linux box, `MULTIFOX_HEADLESS=virtual` (needs `xvfb`) runs browsers on a virtual display, which is harder to detect than plain headless.

Full deployment guide (Ubuntu, systemd, nginx, HTTPS; in Vietnamese): [docs/DEPLOY.md](docs/DEPLOY.md).

## MCP: let AI agents drive the browser

MultiFox ships an MCP server so Claude Code, Claude Desktop, Cursor, VS Code and others can manage profiles and act on pages: navigate, read, click, type, screenshot.

**Quickest:** click **Connect AI (MCP)** in the left sidebar of the desktop app or the web panel. It generates ready-to-paste configs for each AI app with your address and token.

![Connect AI (MCP)](docs/images/en/mcp-guide.png)

MCP is served over HTTP at `/mcp` on MultiFox's own port, so it also works when MultiFox runs on a VPS:

```bash
# Claude Code
claude mcp add --transport http multifox http://127.0.0.1:8000/mcp
# Server with a token:
claude mcp add --transport http multifox https://your-vps.example.com/mcp --header "Authorization: Bearer <token>"
```

```jsonc
// Cursor: ~/.cursor/mcp.json
{ "mcpServers": { "multifox": { "url": "http://127.0.0.1:8000/mcp" } } }
```

Claude Desktop only launches local MCP servers: use `multifox_mcp.py` on the same machine, or the `npx mcp-remote` bridge from another one. The Connect AI dialog generates both.

Then just ask, e.g. *"Open profile tiktok-us-02, go to tiktok.com and send me a screenshot"*.

| Group | Tools |
| --- | --- |
| Profiles | `list_profiles`, `get_profile`, `create_profile`, `update_profile`, `launch_profile`, `stop_profile`, `running_profiles` |
| Cookies & fingerprints | `export_cookies`, `import_cookies`, `get_fingerprint`, `reset_fingerprint`, `check_proxy`, `check_profile_ip` |
| Page | `browser_navigate`, `browser_back`, `browser_snapshot`, `browser_get_text`, `browser_click`, `browser_click_at`, `browser_type`, `browser_press`, `browser_wait_for`, `browser_screenshot`, `browser_evaluate` |
| Tabs | `browser_tabs`, `browser_tab_new`, `browser_tab_select`, `browser_tab_close` |

There is deliberately **no** delete tool, so an agent cannot wipe an account's cookies by mistake. Only `http`, `https` and `about:blank` can be opened; `file://` and `about:config` are blocked.

## Chrome engine

Besides Camoufox (Firefox), a profile can run on the **Chrome** engine: a Chromium build with fingerprint spoofing patched in C++ ([fingerprint-chromium](https://github.com/adryfish/fingerprint-chromium), BSD-3 license). Pick it in **Engine** when creating a profile; it cannot be changed afterwards. The browser build (~140-190 MB depending on the OS, fetched from fingerprint-chromium's GitHub releases and verified by SHA-256) is downloaded in the background as soon as the first Chrome profile is created, or on launch if it is still missing; progress shows in the log. To fetch it ahead of time: `python -m chrome_engine fetch`.

Pick the OS of the machine running MultiFox: a persona of another OS leaks the machine's fonts, and a Linux persona on Windows/macOS is refused because WebGL reveals the real GPU. Supported: Windows x64, macOS Apple Silicon, Linux x64 (fewer tests on real hardware so far). Details and test results (in Vietnamese): [chrome_engine/README.md](chrome_engine/README.md).

Known limitations:

- **Fonts come from the machine.** A persona of another OS shows the machine's fonts, which is why it should use the machine's OS. A macOS host also gives a Windows persona 0px overlay scrollbars.
- **A visible window reports the real monitor size.** fingerprint-chromium 148 ignores its screen-size switches, so profiles on one machine share that screen size; hidden (headless) browsers report 1920x1080.
- **No Widevine.** The build is based on ungoogled-chromium, so DRM video (streaming services) does not play, and a page can check for it.
- **It trails the current Chrome by a few versions.** MultiFox pins fingerprint-chromium 148 because 150 crashes when a page draws emoji on a canvas.
- **WebRTC behind a proxy sends no UDP at all**, the same policy as the WebRTC Leak Prevent extension: no address leaks, but WebRTC calls only work through a TURN server over TCP.

## Cookies and fingerprints

![Cookies & fingerprint](docs/images/en/cookies.png)

Click the cookie button on a profile row to open **Cookies & fingerprint**. **The profile's browser must be stopped**: MultiFox opens the profile headless to read and write cookies.

- Imported session cookies are given a one-year lifetime; otherwise the browser would discard them when it closes.
- "New fingerprint" deletes the stored fingerprint so the next launch presents a different device. Changing a profile's OS also regenerates it.

## Configuration

Everything is optional. To override defaults, copy `.env.example` to `.env`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `MULTIFOX_LANG` | `en` | UI language: `en` or `vi` |
| `MULTIFOX_PROFILES_FILE` | `profiles.json` | Profile list file |
| `MULTIFOX_DATA_DIR` | `camoufox_data` | Data directory, one subdirectory per profile |
| `MULTIFOX_LOG_DIR` | `logs` | Log directory |
| `MULTIFOX_LOG_LEVEL` | `INFO` | Log level |
| `MULTIFOX_PROXY_TIMEOUT` | `10` | Proxy check timeout (seconds) |
| `MULTIFOX_LAUNCH_TIMEOUT` | `90` | How long the API waits for a browser to finish launching (seconds) |
| `MULTIFOX_HEADLESS` | `false` (`true` in server mode) | Hidden browsers: `true`, `false` or `virtual` (Linux + Xvfb) |
| `MULTIFOX_RESTORE_TABS` | `true` | Reopen the tabs from the previous run |
| `MULTIFOX_API_TOKEN` | *(empty)* | Token for the API, web panel and MCP. Required when the API listens beyond `127.0.0.1` |
| `MULTIFOX_API_HOST` | `127.0.0.1` | API host |
| `MULTIFOX_API_PORT` | `8000` | API port |

### Proxy format

`host:port`, `http://host:port`, `https://...`, `socks4://...`, `socks5://...`, optionally with `user:pass@`. The provider format `host:port:user:pass` works too. Blank means a direct connection.

### Data layout

```text
profiles.json                                  profile list (name, engine, proxy, OS, timezone, locale)
camoufox_data/<profile>/                       browser data: cookies, history, localStorage
camoufox_data/<profile>/fingerprint.json       device fingerprint (Camoufox engine)
camoufox_data/<profile>/chrome_persona.json    device fingerprint (Chrome engine)
camoufox_data/<profile>/tabs.json              tabs to reopen on next launch
logs/multifox_YYYYMMDD.log                   daily log
```

> [!WARNING]
> `camoufox_data/` holds the login cookies of every account. Never commit or share it.

## Licence (Pro)

MultiFox is free to use with up to **5 profiles**. There is no account and no login wall: the app opens straight into the free tier.

| | Free | Pro |
|---|---|---|
| Profiles | 5 | Unlimited |
| All features (notes, leak-test, warm-up, synchronizer, RPA, extensions, vault, proxy fail-safe, MCP, API) | Yes | Yes |
| Licence key | — | 1-year key, verified locally and checked in with the licence server |
| Offline grace if the server is unreachable | — | 7 days |

To unlock unlimited profiles, buy a licence key and enter it in the app (the **Licence** button in the sidebar, or the popup that appears when you try to create a 6th profile). The key is verified locally (Ed25519 signature) and checked in with the licence server when one is configured; the key itself is the login — there is no username or password.

- **Status** shows Free or Active, the expiry date, and how many profiles you have used out of the limit.
- A key is valid for about a year; the expiry date is shown after activation.
- If the licence server cannot be reached, the last verified state is kept for a **7-day grace period**.
- A key used on another install locks this install back to the free tier.
- You can change the key or deactivate it at any time from the same Licence dialog.

## Vault (master password)

Without a vault, proxy passwords sit in `profiles.json` in plain text. Set a master password from the **Vault** button in the sidebar (at least 8 characters) and MultiFox encrypts them instead.

- **Encryption.** Secrets are encrypted with **AES-256-GCM** under a key derived from the master password with **argon2id** (time cost 3, 64 MiB memory, parallelism 4). Only ciphertext and the KDF parameters ever touch disk (`vault.json` under the data directory).
- **Locks on start.** After an app restart the vault is locked until you enter the master password. While locked, launches that need vault credentials are refused, and the API answers **423** to every profile/secret operation except the vault status/unlock endpoints.
- **Migration.** Creating or unlocking a vault moves proxy passwords out of `profiles.json` into the vault; the profile keeps only `scheme://host:port`. The vault also holds any other secrets the app stores (extension/API secrets).
- **Cookies stay out.** Browser cookies are not stored in the vault — they stay in the browser's own profile directories, which already encrypt their cookie stores at rest.
- **No recovery.** The master password is never stored. If you forget it, the stored secrets are unrecoverable by design — reset requires the vault to be unlocked first, so the only way back is to delete `vault.json` by hand and start over with an empty vault (losing the stored secrets).

## Auto-update

On launch the app checks in the background (a daemon thread, never blocking the UI) whether a newer release is available, and shows an **"Update available"** notice in the desktop app and the web panel. The **Updates** button in the sidebar shows the current version and offers a manual **Check for updates**.

- **Signed only.** Every update is verified with an **Ed25519 signature plus the SHA-256 hash** of the installer before anything is installed. An unsigned, wrong-signature or tampered update is never installed. The update keypair is **separate from the licence keypair**.
- **Source.** GitHub Releases: the installer (`.exe`, built by GitHub Actions) and a signed manifest file, `update-manifest.json`, attached to the release. The app fetches the manifest from the release's latest download URL (override with `MULTIFOX_UPDATE_MANIFEST_URL`).
- **Manifest format.** JSON with four fields — the signature covers `version`, `sha256` and `url` canonically, in that order, as UTF-8 bytes joined by `\n`:

  ```json
  {
    "version": "2.5.0",
    "url": "https://github.com/Shakeelmaxud/multifox/releases/download/v2.5.0/MultiFox-2.5.0-setup.exe",
    "sha256": "<hex SHA-256 of the .exe>",
    "signature": "<base64 Ed25519 signature over \"2.5.0\\n<sha256>\\n<url>\">"
  }
  ```

  Changing any of the three signed fields invalidates the signature.
- **Install on restart.** The verified installer is staged under the data directory (`updates/`); on user-confirmed restart the app launches the installer and quits so it can replace the files. In dev/source mode (not packaged) the install step is an explicit no-op that says so — it never pretends an install happened.
- **Offline is silent.** If the update server cannot be reached, the app stays on the current version, logs the failure, and shows no error popup.
- **Separate from licensing.** Update checks never touch the licence server, and licence rules change server-side without an app update.

### For the owner: signing a release

The app embeds the owner's real update public key (`UPDATE_PUBLIC_KEY_B64` in `src/services/update/keys.py`). To rotate it, generate a new keypair once, replace the value, and sign each release manifest:

```bash
# 1. Generate the update keypair (private key stays with the owner, never in the repo)
python scripts/sign_update.py init

# 2. Sign a release manifest for the built installer
python scripts/sign_update.py sign --exe dist/MultiFox-2.5.0-setup.exe \
  --version 2.5.0 \
  --url https://github.com/Shakeelmaxud/multifox/releases/download/v2.5.0/MultiFox-2.5.0-setup.exe \
  --out update-manifest.json

# 3. Verify it (also what the app does before installing)
python scripts/sign_update.py verify --manifest update-manifest.json
```

Attach both the `.exe` and `update-manifest.json` to the GitHub Release. The manifest's `url` must be the exact release-asset URL the app downloads.

## REST API

Prefix `/api/v1`. The full reference is at `/docs` while the app is running.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Health check |
| `GET` / `POST` | `/profiles` | List / create profiles |
| `GET` / `PATCH` / `DELETE` | `/profiles/{name}` | Read / update / delete a profile (`engine` cannot change) |
| `GET` / `POST` / `PATCH` / `DELETE` | `/profiles/{name}/extensions` · `/profiles/{name}/extensions/{id}` | Install (multipart file upload) / list / enable-disable / remove extensions |
| `GET` | `/profiles/preloaded` | Preloaded (opt-in) extensions available for a profile's engine |
| `POST` | `/profiles/{name}/extensions/preloaded/{preloaded_id}` | Install a preloaded extension (201; 404 unknown id; 502 download failed; 400 store-only / engine mismatch) |
| `GET` | `/update/status` | Current version, update state, staged version if any |
| `POST` | `/update/check` | Check for a newer release now (verifies the manifest signature) |
| `POST` | `/update/download` | Download + verify the installer into the staged location |
| `POST` | `/update/install` | Launch the installer and quit (packaged app) or report the dev-mode no-op |
| `POST` | `/update/check-async` | Start a background check (202) |
| `GET` | `/licence/status` | Licence tier, expiry, profiles used out of the limit |
| `POST` | `/licence/activate` | Activate a key (`{"key": "MF1-..."}`) |
| `POST` | `/licence/deactivate` | Remove the key, back to the free tier |
| `POST` / `GET` | `/browser/{name}/warmup/start` · `/warmup/stop` · `/warmup/status` | Warm a profile up by visiting sites (202 while running) |
| `GET` / `POST` | `/browser/{name}/leaktest/sites` · `/leaktest` | List leak-test sites / run one and read what it reports |
| `GET` / `POST` | `/sync` | List / start sync sessions |
| `GET` / `DELETE` | `/sync/{id}` | Session status (events replayed, per-target errors) / stop |
| `POST` | `/sync/{id}/event` | Replay one input event into the session |
| `GET` / `POST` / `DELETE` | `/rpa/templates` · `/rpa/templates/{name}` | List / create / delete automation templates |
| `POST` | `/rpa/templates/{name}/run` | Run a template against a running profile (200 completed, 422 failed with the run log) |
| `GET` | `/rpa/runs` · `/rpa/runs/{id}` | Run logs |
| `GET` | `/profiles/{name}/data-dir` | Path of the profile's data directory |
| `POST` | `/profiles/{name}/export` | Export a profile to ZIP |
| `POST` | `/profiles/import` | Import a profile from ZIP |
| `GET` | `/profiles/{name}/cookies?format=json\|netscape` | Export cookies |
| `POST` | `/profiles/{name}/cookies` | Import cookies (`{"content": "<JSON or cookies.txt>"}`) |
| `GET` / `DELETE` | `/profiles/{name}/fingerprint` | Show / generate a new fingerprint |
| `GET` | `/profiles/{name}/ip-check` | Where Cloudflare/ipinfo/ip-api place the profile's exit IP, with mismatch warnings |
| `GET` | `/browser` | Running profiles |
| `GET` | `/browser/{name}/status` | Whether the profile is running |
| `POST` | `/browser/{name}/launch` | Launch and wait until ready or failed (409 if already running or busy) |
| `POST` | `/browser/{name}/stop` | Stop |
| `POST` | `/proxy/check` | Check a proxy |
| `POST` | `/proxy/geo-check` | Same as `ip-check` for an unsaved `{proxy, timezone, locale}` |
| `POST` | `/browser/{name}/page/navigate` · `back` | Open a URL in the active tab, go back |
| `GET` | `/browser/{name}/page/snapshot` · `text` | Accessibility tree of the page (for picking selectors), page text |
| `POST` | `/browser/{name}/page/click` · `type` · `press` · `wait` | Click, type, press a key, wait for an element (Playwright selectors) |
| `POST` | `/browser/{name}/page/click-at` · `keyboard` | Click at coordinates, type into the focused element |
| `GET` | `/browser/{name}/page/screenshot` | PNG of the tab (`?format=json` for base64) |
| `POST` | `/browser/{name}/page/evaluate` | Run JavaScript |
| `GET` / `POST` | `/browser/{name}/page/tabs` | List tabs / open a new tab |
| `POST` / `DELETE` | `/browser/{name}/page/tabs/{index}/select` · `/page/tabs/{index}` | Select / close a tab |
| `GET` | `/mcp/setup?base_url=...` | MCP configs for each AI app (used by the Connect AI dialog) |

With `MULTIFOX_API_TOKEN` set, every request except `/health` and `/info` needs `Authorization: Bearer <token>`.

Examples:

```bash
# Create a macOS profile with a proxy. Add "engine": "chrome" for the Chrome engine (default "camoufox").
curl -X POST http://127.0.0.1:8000/api/v1/profiles \
  -H "Content-Type: application/json" \
  -d '{"name": "tiktok-us-02", "os_type": "macos", "proxy": "socks5://user:pass@203.0.113.10:1080"}'

# Launch. Returns 200 once running, 502 with the reason on failure.
# Add ?wait=false to return immediately (202).
curl -X POST http://127.0.0.1:8000/api/v1/browser/tiktok-us-02/launch

# Export cookies as cookies.txt
curl "http://127.0.0.1:8000/api/v1/profiles/tiktok-us-02/cookies?format=netscape" -o cookies.txt
```

## Development

```bash
pip install -r requirements-dev.txt
ruff check src tests chrome_engine
ruff format --check src tests chrome_engine
pytest                  # real-browser tests skip unless the browsers are fetched
```

Project layout, code conventions and the PR process are in [CONTRIBUTING.md](CONTRIBUTING.md) (Vietnamese; issues and PRs in English are welcome). UI changes follow [DESIGN.md](DESIGN.md) and touch both the desktop app and the web panel. Release notes: [CHANGELOG.md](CHANGELOG.md).

## Contributing

Contributions of all kinds are welcome: bug reports, feature ideas, docs, translations and code.

- Bugs and ideas: open an [issue](https://github.com/Shakeelmaxud/multifox/issues/new/choose) from a template.
- Code: read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.
- Security issues: **do not** open a public issue, see [SECURITY.md](SECURITY.md).
- Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

If MultiFox is useful to you, consider giving it a ⭐ on GitHub.

## Responsible use

Anti-detect browsers are legitimate tools for privacy, web testing and agencies managing client accounts. Running multiple accounts on one platform may still violate the terms of Facebook, TikTok, Google, Shopee and others. You are responsible for how you use this software.

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 chienbm98.

## Acknowledgements

- The [Camoufox](https://github.com/daijro/camoufox) browser by daijro.
- [fingerprint-chromium](https://github.com/adryfish/fingerprint-chromium) by adryfish for the Chrome engine (BSD-3).
- The [Be Vietnam Pro](https://github.com/bettergui/BeVietnamPro) and [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) fonts, SIL Open Font License (`src/assets/fonts/`).
- MultiFox rebrand and distribution by Shakeel Ahmad (Facebook: https://www.facebook.com/shakeelmaxud).

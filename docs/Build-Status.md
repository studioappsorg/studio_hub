# StudioHub build status

## Functional hub (from 5 Dec 2026)

The next phase is in `StudioHub-Functional-Design.md` and `StudioHub-Functional-Iterations.md`
(F0–F10). Progress:

| # | Iteration | Status |
|---|-----------|--------|
| F0 | Shared UI kit and the two-panel shell (hub 0.2.0) | Built; studioapps-common v0.1.0 released |
| F1 | Contract 2 groundwork, History and signed-in devices (hub 0.3.0) | Built; builds on F0 |
| F2 | Shared business settings and email (hub 0.4.0, Campaign, Ledger) | In progress |
| F3–F10 | | Not started |

### F0: shared UI kit and the two-panel shell (hub 0.2.0)

**studioapps-common 0.1.0** ([studioappsorg/studioapps-common](https://github.com/studioappsorg/studioapps-common)):
- `@studioapps/ui`: toolbar (menus, counts, greyed-out items with a reason), the two side panels and
  splitters taken from Ledger, drawers on screens under 1400 px, `SettingsGate`, `LockedField`,
  `ConfirmDangerous`, page parts and form fields, remembered choices per app, the shared theme cookie.
- AA contrast fixes for every app that adopts the kit, checked by a test of every text colour in both
  themes: muted text #7a6f5e → #6e6352, light success #237a4b → #1f7044, dark accent #3b7dd8 →
  #2f6bc4, and the brand's accent word now uses the link colour.
- The Python namespace modules (`studioapps.settings`, `.mail`, `.auth`, `.customers`), empty until F2.
- Installed without a registry or token: Python from the git tag, the UI kit from the `.tgz` attached
  to the GitHub release.

**StudioHub 0.2.0:**
- The toolbar: Home, People, Apps, and Server (Email, Backups) on a self-hosted hub or Backups on a
  hosted one. Admins see Email greyed out with "Only owners can change settings. Ask {owner}." and
  the Email screen itself shows the same if reached directly. Members see Home only.
- The name menu holds Your details, the theme and Sign out.
- **Left panel, Needs attention** (`GET /_hub/me/attention`, every screen, checked again on each
  move and every minute):
  - the owner's setup checklist: email (self-hosted), first app, invite your team, first backup;
  - items for owners and admins: apps not taking changes, a failed install or update in the last day,
    people needing help signing in, no backup for 2 days, invites not accepted after 7 days, updates
    ready;
  - the person's apps, for quick access.

  Counts show on the toolbar section each item links to.
- **Right panel, About this screen:** help for every screen; a person at a glance on their page.
- Old addresses redirect: `/account` → `/people`, `/account/users/…` → `/people/…`,
  `/account/apps` → `/apps`, `/account/backups` → `/backups`, `/account/email` → `/server/email`.
  The "logins moved" email links to `/people`.
- The session carries `owner_name`, signed in only, for "Ask …".
- Empty Home for an admin has an "Add your first app" button.

**How it was tested:**
- 132 server tests pass (6 new for the attention endpoint and the owner's name), 6 skipped without
  Caddy, as before; ruff, ruff format and mypy (strict) clean.
- Web typecheck and build clean.
- The kit: 12 tests (render tests for the toolbar, gates and locks; the contrast check).
- Checked in Chrome at 1500 px and 900 px, light and dark:
  - both panels, folding, the drawer at 900 px with Escape to close;
  - an admin's greyed-out Email in the Server menu, with its reason, and the gate on `/server/email`;
  - `/account/users/x` going to `/people/x`.

The hub installs the kit from the studioapps-common v0.1.0 release file (released 5 Dec 2026
from Actions → Release → Run workflow; Claude Code sessions can't push tags or publish releases).

### F1: contract 2 groundwork, History and signed-in devices (hub 0.3.0)

- **Contract 2 manifests:** the hub reads `uses_settings`, `events`, `actions`, `stats`, `search`,
  `attention` and `customer_paths` into typed models, and `GET /_hub/apps` shows them under `declares`.
  Contract 1 manifests load as before, and fields from newer apps are ignored rather than refused.
- **Events:** `POST /_hub/api/apps/{app}/events` takes the contract 2 body as well as the old one.
  - A repeated app event `id` is stored once.
  - A declared feed event gets its summary filled in from the data, ready for F4's activity.
  - The hub accepts both shapes, so apps can move to contract 2 whenever they're ready.
- **User replaces Member** (migration 008 rebuilds `account_roles`). Invites still accept `"member"`
  for one release. Apps never saw account roles, so nothing changes for them.
- **History** (`audit` table, `GET /_hub/history`, `GET /_hub/history.csv`, the History screen):
  - **What's recorded:** every change made in the hub, written in the same transaction as the change,
    with who, a plain summary, the device and the IP address. That covers:
    - signing in and failed sign-ins, signing out;
    - invites, renames, role changes, suspensions, removals;
    - access to apps;
    - support access;
    - ownership hand-over;
    - backups, restores and exports;
    - deletion and keeping the account;
    - installs and updates;
    - update settings;
    - the mail server;
    - recovery requests and decisions;
    - password changes and signing out devices.
  - **The screen:** filter by person, kind and dates, page with Show more, download the CSV.
  - **Safety:** cells that look like formulas are made text in the CSV, and secret-looking details are
    never stored.
  - **Retention:** housekeeping removes entries over a year old.
- **Signed-in devices:** Your name menu > Signed-in devices lists each session in plain words
  ("Chrome on Mac") with an IP address and times.
  - People can sign out any other device, or all of them.
  - Admins see the same on a person's page, and can sign them out of a device under the same rules
    as changing them.
  - Ending a session tells the apps (`revoke_sessions`).
- **New sign-in emails:** "Was this you?" when someone signs in from a device they haven't used
  before. On by default for owners and admins, and each person can turn it on or off. The first
  sign-in after the upgrade doesn't count as new.

**How it was tested:**
- 147 server tests pass, 15 of them new for F1, including:
  - the member → user upgrade on a database at migration 007;
  - an event sent twice;
  - History's exact entries, with the right person, for a run of changes;
  - paging and filters, the CSV and formula cells, secrets kept out, the yearly trim;
  - ending a device signing it out on its next request;
  - the new-device email rules.
- Ruff, ruff format and mypy (strict) are clean, as are the web typecheck and build.
- The real server was upgraded from 0.2 data: migration 008 ran and the roles carried over. History,
  Signed-in devices and a person's page were checked in Chrome.

### F2: shared business settings and email (in progress)

Done so far:
- **studioapps-common 0.2.0** ([PR #4](https://github.com/studioappsorg/studioapps-common/pull/4)):
  - `studioapps.settings`: the sections, validation, country defaults, and `SettingsStore`
    (the app's own copy, marked app or hub, locked only in hub mode, released when leaving);
  - `studioapps.mail`: `Message`, SMTP and hub senders, and a retrying `MailQueue`.

Still to do, in this order:
1. **Release studioapps-common 0.2.0** (Actions → Release → Run workflow, `0.2.0`).
2. **Hub:**
   - migration 009: `account_settings` and `accounts.settings_version`;
   - the **Business** section: a card per settings section, logo upload into
     `/data/<account>/_hub/brand/` served at `/_hub/brand/{account}/…`, previews, role names, and
     per-area admin permission (sending and tax owner-only by default);
   - push (`settings` job → `PUT /_studio/accounts/{a}/settings`) and pull
     (`GET /_hub/api/apps/{app}/accounts/{a}/settings?version=`);
   - joining: ask an app for its values and offer them, side by side where they differ;
   - `POST /_hub/api/apps/{app}/accounts/{a}/mail`, handed to Campaign's Notifications when
     Campaign is installed, otherwise plain text; one mail log; "Send a test";
   - hosted: the DNS records for the sending domain (Cloudflare API where it applies);
   - the server mail as the fallback when an account has none set up.
3. **Campaign:**
   - settings on `studioapps.settings`;
   - `SettingsGate` for non-owners;
   - `uses_settings` in its manifest, and the settings endpoints;
   - Notifications taking messages from the hub;
   - bulk sending using the shared `sending` section by default.
4. **Ledger:**
   - the same settings change;
   - the hub's values as defaults for new books (existing books keep their own);
   - invoice emails through the hub in hub mode;
   - the whole Settings screen behind `SettingsGate`.
5. The "Done when" checks in StudioHub-Functional-Iterations.md, standalone and in hub mode.

## Before this phase

Iterations 0–11 are built and tested, and StudioHub now runs behind the server's shared Caddy (below). Iteration 12 is blocked because the code for the other three apps isn't available here.

## What's done

| # | Iteration | How it was tested |
|---|-----------|-------------------|
| 0 | Skeleton | Container image builds; hub serves its page |
| 1 | Accounts and login | Sign up, sign out, sign in; wrong passwords rate-limited |
| 2 | Users, invites, roles | Invite → reset email → member sees only granted apps |
| 3 | Gateway | Real Caddy 2.10 `forward_auth`; signed-out, no-access and granted users each behave correctly |
| 4 | MailStudio behind the hub | One login into MailStudio from the dashboard; same build still runs standalone with F5 |
| 5 | Two-way sync | Grants arrive in seconds; changes made while MailStudio was stopped arrive on restart |
| 6 | Hosted mode | Two companies on their own subdomains, unable to reach each other's data |
| 7 | Importing local logins | Three local MailStudio users imported, reset emails sent, local logins removed as each finished |
| 8 | Backups and exports | Account restored from a snapshot; export imported into a second hub |
| 9 | Hosted beta readiness | Owner hand-over, support access, status page, security review |
| 10 | Runner | Install, update and automatic rollback of a broken version, with routes pushed to a real Caddy |
| 11 | Bootstrap and setup wizard | Fresh hub → setup code → address check → Caddy switches to HTTPS → hub restarts → owner account created at `https://studio.acme.test` |

The suite has 122 tests passing, none skipped when `caddy` is installed; ruff, mypy (strict) and shellcheck are clean.

## MailStudio from the catalog (25–26 Nov 2026)

The first app all the way through: StudioHub lists MailStudio as available, installs it, and the
owner opens and uses it through the hub's sign-in. MailStudio's hub support is **MailStudio
0.9.1**, on [studioappsorg/mail_studio](https://github.com/studioappsorg/mail_studio), delivered
as a patch (`mail_studio-0.9.1-studiohub.patch`) on top of its 0.9 accounts work.

- **StudioHub's accounts are MailStudio's**, with the same ids, and its roles (Owner, User) are
  MailStudio's. Each account's data is in `/data/<account>/mail/`; MailStudio's main database
  (its copy of the people, members and API keys) is in `/data/_apps/mail/`, a folder the hub now
  makes for each app it installs, owned by the apps' user.

- **The catalog comes from an address** (`STUDIOHUB_CATALOG_URL`), fetched every 6 hours and when
  an owner presses **Check for new apps and versions**. Entries whose image isn't from the
  registry and pinned by digest are left out; a catalog where nothing passes is ignored.
  `catalog/catalog.json` is the published copy; `scripts/catalog-entry.sh` prints an entry.
- **Images come from GHCR**, `ghcr.io/studioappsorg/` (was the planned registry.getstudioapps.com).
  The hub accepts one registry prefix, so StudioHub's own image is expected there too.
  StudioHub now has CI and a release workflow that pushes `ghcr.io/studioappsorg/studiohub`;
  MailStudio's release writes its digest in the run's summary, ready for the catalog.
- **Installing gives each account's owner the app's owner role**, and tells the app about them.
- **Account folders belong to the apps' user** (10001, `STUDIOHUB_APP_UID`): the hub makes
  `/data/<account>/` theirs before provisioning, and again after a restore or an import. Before,
  an app running as 10001 couldn't have made its folder in it.

- **LedgerStudio 0.9.17 runs behind the hub too** (29 Nov 2026), at `/ledger`, and is in the
  catalog beside MailStudio. Its roles are Owner, Bookkeeper and Accountant, and a person's role
  applies to every set of books in the account. Its books are in `/data/<account>/ledger/books/`,
  its main database in `/data/_apps/ledger/`. `install/apps-test.sh` installs both apps on one
  server and uses each through the hub (16 checks, passing on real Docker with local images).
  **`_apps/<app>/` isn't in the hub's backups yet**, and for LedgerStudio that folder lists the
  books, so a restore without it would leave the books unlisted.

### How it was tested
- `install/mail-test.sh`, 14 checks on real Docker. `bootstrap.sh` sets up the shared Caddy and
  the hub, the catalog offers MailStudio, and the runner installs it: started as user 10001 on
  `studioapps`, healthy, registered, turned on and routed. The hub's signed call creates
  `/data/acme-bakery/mail/`, and the hub tells MailStudio about the owner. The web app loads at
  `/mail/` with the hub's bar, and MailStudio knows who's signed in. Changes need the hub's
  security token, unsubscribe pages are public, and signed out you're sent to sign in. Another
  container can't pretend to be the gateway.
- **Not tested here: the download from GHCR.** Neither GHCR nor a local registry could be used
  from the build machine, so the test skips the runner's pull and registry check. `--pull`, with
  images pinned by digest, runs that too; do it once on the test server.
- The images were built locally from Python 3.13, as for the shared Caddy tests.
- 124 StudioHub tests and 258 MailStudio tests pass (12 of them new, for hub mode).

### Before the first real install
1. Apply the patch to MailStudio, merge it, and tag **v0.9.1**. Make the
   `ghcr.io/studioappsorg/mailstudio` package public.
2. Tag StudioHub's first release, make `ghcr.io/studioappsorg/studiohub` public, and put its digest in
   `install/bootstrap.sh` (the `IMAGE` line still has zeros).
3. Put MailStudio's digest in `catalog/catalog.json` and upload it to
   `https://getstudioapps.com/catalog.json`. Publish `edge.sh` (see below).
4. On the test server: `install/mail-test.sh --pull` with the real images.
5. For LedgerStudio: tag **v0.9.17** in studioappsorg/ledger_studio, make the
   `ghcr.io/studioappsorg/ledgerstudio` package public, put its digest in `catalog/catalog.json`,
   then on the test server `install/apps-test.sh --pull` with the real images.

## Shared Caddy (25 Nov 2026)

StudioHub no longer runs a Caddy of its own. It sits behind the server's shared Caddy from
**studio-edge** (`edge.sh`, installed as the `studioapps` command), as shared-caddy-plan.md
describes, so it can share a server with the other Studio apps.

- **The edge:** one Caddy 2.10 in `/opt/studioapps/edge`, holding ports 80 and 443, at
  `172.31.250.2` on the `studioapps` network (`172.31.250.0/24`). Each app owns one file in
  `sites/`; `studioapps site add|remove` checks the whole configuration with `caddy validate`
  before reloading and puts a refused file back.
- **StudioHub's site:** `studiohub.caddy` holds the hub's address and every `/<app>/` route
  through its sign-in check. The hub rewrites it after every change, under the same lock as
  `studioapps`, by running `caddy validate` and `caddy reload` in the edge's container
  (`docker exec` through the socket it already has). Caddy's admin API stays inside that
  container; the `control` network is gone.
- **Where things live:** StudioHub in `/opt/studioapps/studiohub` (was `/srv/studio`). Apps it
  installs join `studioapps` and trust only `172.31.250.2`; apps reach the hub at
  `http://studiohub-app:8090`, a network alias a self-update carries over.
- **After the domain is set,** the server's IP address redirects to it.
- **The bootstrap** installs `studioapps` pinned to edge 0.1.0 and its SHA-256, keeps a newer one
  another app installed, and runs `studioapps edge ensure` before starting the hub.

### How it was tested
- studio-edge's `tests/edge-test.sh`: 24 checks against real Docker and Caddy 2.10: subnet
  clash, ports held by an old-style Studio Caddy or anything else, good, broken, replaced,
  duplicate and removed site files, backups, and a restart.
- `install/server-test.sh`: the real `bootstrap.sh` on Docker, in both orders (StudioHub first,
  and another app first). The hub answers at the server's IP and writes its own routes into the
  shared Caddy while the other app carries on. An app behind the hub gets `X-Studio-*` from the
  hub only, and neither a browser nor another container can fake its address.
- The images were built locally (Docker Hub isn't reachable from the build machine): Caddy 2.10
  from its release binary, and StudioHub from Python 3.13 rather than the Dockerfile's 3.12.
  **Run `install/server-test.sh` once with the real Dockerfile image before release.**

### Still to do for the shared Caddy
- **Publish edge.sh** at `https://getstudioapps.com/edge/edge-0.1.0.sh`, byte for byte (the
  bootstrap checks its SHA-256).
- **Moving an old-style install** (an app with its own Caddy, like AstrologyStudio now) is the
  next step in the plan, done in that app's installer. Until then `studioapps edge ensure` stops
  and says which app's Caddy holds the ports.
- MailStudio, LedgerStudio, FormStudio and BookingStudio installers move to `studioapps site add`
  the same way.

### Fixed during iteration 11's live test
- The hub's Content Security Policy blocked the wizard from checking the new HTTPS address. Before the first account exists, the policy now also allows `https:` connections. Once setup is finished it goes back to `'self'` only, and a test covers this.
- After the move to HTTPS, the setup code in the link wasn't used, so the owner was asked for it again. Now it's checked automatically and removed from the address bar. The address step is also skipped once the page is already on HTTPS.

## Changes from the design

- Passwords use **scrypt** instead of Argon2id. This is MailStudio's existing code and needs no extra dependency.
- **Caddy 2.10 or later is required.** Older versions leaked placeholder text into headers, so the hub now always sends every `X-Studio-*` header, leaving unused ones empty.
- App manifests gained **`public_paths`** and **`api_paths`**. These cover pages with no login, such as unsubscribe links, and API calls that should get a 401 rather than a redirect.
- The hub container **runs as root**. Its user ID clashed with the user ID inside MailStudio's container on shared data folders.
- ~~A separate internal **`control` network** carries Caddy's admin API.~~ Replaced by the shared Caddy (above): the hub writes a site file and reloads Caddy inside its container. Apps find the hub at `STUDIOHUB_APP_HUB_URL` (`http://studiohub-app:8090`).
- Hosted **signup runs on its own host**: the bare domain or `STUDIOHUB_SIGNUP_HOST`.
- Off-site backups use a **command you configure**, such as rclone or restic. The hub doesn't talk to S3 itself.

## Not yet tested for real

Nothing here ran on a real VPS, a real Docker Engine, real DNS or Let's Encrypt:
- The runner was tested with a stand-in for Docker plus a real Caddy. (The shared Caddy and the bootstrap have since run on a real Docker Engine; see above.)
- The wizard was tested with Caddy's internal certificates and a local hosts entry.
- `bootstrap.sh` passes shellcheck and `--dry-run`.

The first real run of `install/cloud-init.yaml` on Vultr is iteration 11's actual "done when" test. The image digest in `bootstrap.sh` is still a placeholder until a release is pushed to the registry.

## Things only you can do

These are listed in `docs/Hosted-Beta-Checklist.md`:
- set up DNS, including the wildcard for `*.getstudioapps.com`;
- set up the registry and sign images;
- set up SES sending;
- choose the off-site backup target;
- write the terms and privacy pages;
- pick the beta companies.

## MailStudio

~~The MailStudio changes are on a local branch, `studiohub`, in this session's copy of the repo.~~
That branch was never pushed. MailStudio's hub support was rebuilt, now as 0.9.1 on
studioappsorg/mail_studio (above).

## Iteration 12 — blocked

Retrofitting LedgerStudio, FormStudio and AstrologyStudio needs their code. Either way below works:
- connect GitHub in claude.ai settings, if the repos are mirrored there, or
- attach each repo as a zip. Your Gitea at gitzone.net can't be reached from this session.

MailStudio's retrofit is the template for the other three:
- `studio.py` middleware;
- `studio_sync.py` endpoints;
- manifest and icon;
- base path;
- the "Server behind StudioHub" launch config.

LedgerStudio's multiple database files fit `/data/<account>/<app>/` as they are.

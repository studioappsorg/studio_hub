# StudioHub — Design

20 November 2026 · Gavin

## Overview

StudioHub is the first app installed on a Studio Apps server. It holds one list of users, decides which apps each user can open and in which role, and installs and updates the apps. Every app trusts it for sign-in, so one email and password works across all of them.

It replaces the SignInStudio plan (Pocket ID + SCIM) and absorbs the earlier server-management app idea. The signup and account code comes from ephemeralREST's federated services; ephemeralREST itself stays an independent chart API.

Principles:

- One codebase for hosted and self-hosted, never a fork.
- As easy to install as any Studio app: one container, one data folder, no ongoing maintenance.
- User data always lives in SQLite files, one folder per account.
- Apps never read the hub's database. They trust headers from the gateway, or signed tokens.
- Hosted accounts use StudioHub sign-in only; self-hosted apps keep their local login as a fallback when the hub is down.
- The owner manages users and access themselves; no Studio Apps admin has to enable anything.

## Deployment modes

The same hub and the same app images run in both modes. Only who runs the containers, and how many accounts a server holds, changes.

| | Hosted | Self-hosted |
| --- | --- | --- |
| Where the hub runs | Gavin's server, remote from the owner | The owner's VPS, first app installed |
| Accounts per server | Many | One |
| App installs | One shared install per app, serving every account | One install per app |
| Address | `mycompany.getstudioapps.com` | The owner's own domain |
| Who runs containers | The hub's built-in runner on Gavin's servers | The hub's built-in runner, through the local Docker socket |
| Storage | SQLite, one folder per account | SQLite, one account folder |

Apps never know which mode they're in: they read the account from a trusted header and open that account's folder. Moving an account between modes means copying its folder and changing one route.

A dedicated install for one company (premium tier, pinned version) is the same images with a single account, so it needs no extra code.

## Accounts, URLs and routing

Each account gets a subdomain, and each app is a path under it: `mycompany.getstudioapps.com/mail`, `/ledger`, `/forms`, `/astrology`.

**Account username rules**

- Chosen at signup; becomes the subdomain and the account's folder name.
- Lowercase letters, digits and hyphens only; starts with a letter; 3–40 characters; no leading, trailing or double hyphens.
- Reserved: `www`, `manage`, `id`, `api`, `admin`, `mail`, `app`, `apps`, `status`, `help`, `support`, `billing`, every app's name and path.
- Renames are not allowed at first. If added later, a rename moves the folder and leaves a redirect.

**What each URL serves**

| URL | Served by | Shows |
| --- | --- | --- |
| `mycompany.getstudioapps.com/` | Hub | Studio Apps login, then the dashboard of apps this user can open |
| `/account` | Hub | Owner/admin screens: users, app access, roles, installs, backups |
| `/mail`, `/ledger`, … | Each app | The app, after the hub has checked access |
| `/_hub/…` | Hub | Auth check, app bar, logout, hub API |

**Routing**

- One Caddy gateway with a single `*.getstudioapps.com` wildcard certificate.
- Every request to an app path goes through Caddy's `forward_auth` to `/_hub/auth`. The hub resolves the subdomain to an account ID from its own table, checks the session and the user's grant for that app, and replies.
- Allowed: the hub returns `X-Studio-Account`, `X-Studio-User`, `X-Studio-Email`, `X-Studio-Name` and `X-Studio-Role`, and Caddy copies them onto the request to the app.
- Not signed in: redirect to `/` with a return address. Signed in without a grant: a "no access" page.
- Caddy strips any `X-Studio-*` header sent by the browser before forwarding.
- Self-hosted uses the same layout on the owner's domain (`yourdomain.com/mail`), so apps support one routing mode only.

```mermaid
flowchart LR
    B["Browser<br/>GET /mail"] --> C["Caddy gateway<br/>strips X-Studio-*"]
    C -- auth check --> H["StudioHub<br/>checks session and grant"]
    H -- headers or redirect --> C
    C --> A["MailStudio<br/>one shared install"]
    A --> D["Account folder<br/>/data/mycompany/mail"]
    H -. pushes user changes .-> A
```

The hub sits beside the request path, not in it: Caddy asks it once per request, then talks to the app directly. Provisioning runs separately, over the internal network.

## Data layout

All user data is SQLite, one folder per account and one subfolder per app. The hub's own data sits beside the accounts.

```
/data/
  _hub/
    hub.db            accounts, users, grants, sessions, app registry, jobs
    keys/             signing keys, created on first run
  mycompany/
    mail/             MailStudio's .db files
    ledger/           LedgerStudio's .db files (several)
    forms/
    astrology/
  othercompany/
    ...
```

- **Folder from ID, never from the request.** Apps build the path from `X-Studio-Account`, which the hub set after its own lookup. Before opening, an app checks the value matches the username rules.
- **Connections opened on demand.** Each app keeps a small cache of open databases per account and closes idle ones. WAL mode and `busy_timeout` on every connection.
- **Migrations per account, run lazily.** An app records its schema version in each database and migrates the first time it opens that account's files after an update. A failed migration blocks only that account and is reported to the hub.
- **Backups.** The hub snapshots each account folder on a schedule using SQLite's online backup API, so files are consistent while apps are running. Restores are per account.
- **Export and import.** An account export is its folder plus its users and grants from `hub.db`, zipped. Importing it into a self-hosted hub (or back) is the migration path between modes.
- **Deleting an account** removes its folder and its rows in `hub.db`, after a grace period.

## Identity and access

The owner manages one list of users per account and, for each user, which apps they can open and their role in each. No grant means no access.

**Data model (`hub.db`)**

| Table | Key fields |
| --- | --- |
| `accounts` | id, username, display name, plan, status, created |
| `users` | id, account id, email, name, password hash, status (invited, active, suspended), created |
| `account_roles` | user id, role: owner, admin or member |
| `apps` | id, slug (`mail`), name, version, manifest JSON, status, install path |
| `grants` | user id, app id, role (from that app's manifest) |
| `sessions` | id, user id, created, last seen, expires, IP, user agent |
| `recovery_requests` | user id, requested, approved by, expires |
| `jobs` | id, type, account id, payload, status, attempts, log |
| `events` | app id, account id, type, payload, received |
| `local_imports` | user id, app id, local user id, imported, reset sent, reset done, local account deleted |

**Account roles**

- **Owner:** one per account. Everything an admin can do, plus billing, export and deleting the account. Ownership can be handed to another admin.
- **Admin:** manages users, grants, roles, installs, updates and backups.
- **Member:** signs in and opens the apps they've been granted.

**App roles** come from each app's manifest (for example MailStudio: owner, editor, viewer). The hub shows them as a dropdown per user and per app, and never hard-codes an app's roles.

**Sign-in and sessions**

- Email and password at the account's `/`; passwords hashed with Argon2id. Passkeys are a later addition.
- One session cookie set by the hub: `HttpOnly`, `Secure`, `SameSite=Lax`, host-only to the account's subdomain.
- Sessions expire after inactivity; "sign out everywhere" deletes them all and tells every app to drop its own caches.
- Rate limits on login, signup and password reset, per IP and per email.

**Recovery**

- Self-service password reset by email.
- Assisted recovery: an owner or admin approves a reset for a user who has lost email access. If the owner is locked out, a hosted owner contacts support; a self-hosted owner runs a recovery command on the server.

**Local logins and migration**

- **Hosted:** StudioHub sign-in only. Apps run with their local login turned off.
- **Self-hosted:** each app keeps its local username and password login as a fallback when the hub is down.
- **Existing local logins are migrated to the hub.** When an app's data comes under StudioHub (an app enabled for an account, or a self-hosted account imported to hosted), the hub reads the app's local users:
    1. Each local user is imported as a StudioHub user, with a grant matching their local role. If the email already exists in the account, the grant is added to that user instead.
    2. The owner and admins are notified with the list of imported users.
    3. Each imported user gets a password-reset email to set their StudioHub password.
    4. Once they've set it, the hub tells the app to delete the local account.
    5. Until then the user can't sign in on hosted; the owner can resend the email from the users screen.

## App contract

Every Studio app meets the same contract, so the hub can install, provision and route to it without app-specific code. MailStudio is retrofitted first as the reference.

**Manifest** (served at `/_studio/manifest`, also baked into the image as a label)

```json
{
  "slug": "mail",
  "name": "MailStudio",
  "version": "1.4.0",
  "contract": 1,
  "roles": [
    {"id": "owner", "name": "Owner"},
    {"id": "editor", "name": "Editor"},
    {"id": "viewer", "name": "Viewer"}
  ],
  "default_role": "viewer",
  "icon": "/mail/static/icon.svg",
  "port": 8000,
  "settings": []
}
```

**Running under the hub**

- **Base path.** The app reads `STUDIO_BASE_PATH` (for example `/mail`) and every route, asset URL, redirect, cookie path and front-end fetch respects it.
- **Identity from headers.** When `STUDIO_HUB=on`, the app takes the account, user and role from the `X-Studio-*` headers and shows no login screen of its own. It accepts those headers only from the gateway's network, never from the public interface.
- **Local users table.** Apps keep their own copy of users (for "created by" and similar). It's filled by the hub's provisioning calls, and an unknown user arriving in the headers is added on the spot as a safety net.
- **Standalone mode.** With `STUDIO_HUB=off`, the app uses its local username and password login and a single account folder, exactly as today. One press of play in VS Code still runs it.
- **App bar.** The app includes `/_hub/bar.js`, which draws a slim header with the Studio Apps dashboard link, the app switcher and the user menu.
- **Cookies and storage.** Any app cookie is scoped to the app's own path. The app sets a strict Content Security Policy.

**Endpoints each app exposes to the hub**

These listen on the internal Docker network only; Caddy never routes them. The hub calls them with a short-lived JWT it signed, and the app checks it with the hub's public key.

| Method and path | Purpose |
| --- | --- |
| `GET /_studio/manifest` | App info, version and roles |
| `GET /_studio/health` | Status, version, schema version |
| `POST /_studio/accounts/{account}/provision` | Create the account's folder and databases when the app is enabled for it |
| `POST /_studio/accounts/{account}/deprovision` | Disable the app for that account; data is kept until the account is deleted |
| `PUT /_studio/accounts/{account}/users/{user_id}` | Create or update a user: email, name, role, status |
| `DELETE /_studio/accounts/{account}/users/{user_id}` | Remove that user's access |
| `POST /_studio/accounts/{account}/sessions/revoke` | Drop any cached state for a user after sign-out everywhere |
| `GET /_studio/accounts/{account}/stats` | Optional summary numbers, for DashboardStudio later |
| `GET /_studio/accounts/{account}/local-users` | List the app's local logins (email, name, role) for import to the hub; never password hashes |
| `DELETE /_studio/accounts/{account}/local-users/{local_id}` | Delete a local login once its user has set a StudioHub password |

User payloads use SCIM-style field names (`userName`, `name`, `emails`, `active`), so full SCIM stays possible later.

## Hub API

The hub has three groups of endpoints: ones the gateway calls on every request, ones apps call, and the owner/admin API behind the hub's own screens.

**Called by the gateway and the browser**

| Method and path | Purpose |
| --- | --- |
| `GET /_hub/auth` | `forward_auth` check: session + grant for the app in the original URI; returns the `X-Studio-*` headers or a redirect |
| `GET /_hub/bar.js` | The app bar script: dashboard link, app switcher, user menu |
| `GET /_hub/me/apps` | Apps the signed-in user can open, with icons and paths |
| `POST /_hub/login`, `POST /_hub/logout` | Sign in and out |
| `POST /_hub/password/reset` | Start a self-service reset |

**Called by apps**

Apps authenticate with a credential the hub creates when it installs them (one per app install, passed as a secret file).

| Method and path | Purpose |
| --- | --- |
| `GET /_hub/api/apps/{app}/accounts/{account}/users` | Full user list for that app and account, for the periodic sync |
| `GET /_hub/api/apps/{app}/accounts` | Accounts that have the app enabled, for background jobs |
| `POST /_hub/api/apps/{app}/events` | App reports changes: version, migration result, a local user added, an error |
| `GET /.well-known/jwks.json` | Public keys for checking hub-signed JWTs |

**Owner/admin API** (used by the hub's screens, checked by account role)

| Area | Endpoints |
| --- | --- |
| Signup | `POST /_hub/signup` (hosted only): username, email, password; email verification |
| Users | List, invite, update, suspend, remove; resend invite; approve assisted recovery |
| Access | Set or remove a grant: user, app, role |
| Apps | List installed and available apps; enable or disable per account; install, update, roll back (self-hosted and dedicated) |
| Backups | List snapshots, run one now, restore one |
| Account | Rename display name, hand over ownership, export, delete |

**Keeping apps in step: push, then pull**

1. A change in the hub (new grant, role change, suspension) writes a job.
2. The job calls the app's `PUT` or `DELETE` user endpoint, retrying with back-off while the app is down.
3. Every app also pulls its user list for each enabled account hourly, on startup, when the hub reports a failed push, and when an admin presses "Resync now". The hub keeps a change counter per account; the app sends the last version it saw and gets "no change" back if nothing moved, so the hourly check costs almost nothing.
4. Because `/_hub/auth` checks the grant on every request, a removed grant blocks access at once, even before the app hears about it.

**Later: apps outside this setup.** For a Studio app on another server, the hub adds standard OIDC endpoints (`/authorize`, `/token`, `/userinfo`, discovery) and a pairing-code flow to register it. Nothing in the contract above changes.

## Installer and runner

The hub never calls Docker directly. It writes jobs, and a runner module carries them out. Self-hosted, the runner is built into the hub and uses the local Docker socket. If a hosted hub later manages an owner's own VPS, the same runner ships as a small agent that connects out to the hub and pulls jobs, with no open ports.

**Jobs**

| Job | What the runner does |
| --- | --- |
| `install_app` | Pull the image, create its data mount and secret, start it on the internal network, wait for health, read the manifest |
| `update_app` | Pull the new image, start it beside the old one, check health, switch the Caddy route, stop the old one; roll back on failure |
| `remove_app` | Stop and remove the container and route; data is kept |
| `reload_routes` | Rewrite the hub's site file in the server's shared Caddy (studio-edge), checked by Caddy before it's reloaded |
| `backup` | Snapshot account folders with SQLite's backup API, then copy to local or off-site storage |
| `restore` | Stop the account's access briefly, restore the folder, re-enable |
| `update_hub` | Self-update: start the new hub, check health, hand over, keep the old image for rollback |

**Rules**

- Images only from the Studio Apps registry, pinned by digest and signature-checked.
- The runner accepts only the job types above; there is no "run a command" job.
- Each app container gets only its own `/data/<account>/<app>` mounts (self-hosted) or `/data` read-write for its app subfolders (hosted shared install), plus its secret file.
- Every job keeps a log the owner can read in the hub.

**Hosted operations.** On Gavin's servers, app installs and updates are done by the same runner for the shared installs. One `update_app` updates every account at once, and each account migrates lazily on its next open.

## VPS image and first run

A self-hosted server needs only Docker, Caddy and the hub. Every other app is pulled from the registry when the owner installs it, so the image rarely needs rebuilding.

**Ways to get a server**

- **Bootstrap script:** one command on a fresh Ubuntu or Debian VPS installs Docker, Caddy and the hub.
- **Cloud-init:** the same script pasted as user data when creating the VPS, so it works on Vultr, DigitalOcean, Hetzner and others.
- **Marketplace image:** a snapshot or one-click listing built from that script.

**First boot**

1. Generate signing keys, the hub database and Caddy's admin credentials. Nothing secret is baked into the image.
2. Generate a one-time setup token and show it in the provider's console (and the welcome email, where the listing sends one).
3. The hub serves a setup page on the server's IP that accepts nothing without that token.

**Setup wizard**

1. Enter the setup token.
2. Enter the domain the suite will live on (for example `studio.yourdomain.com`). The hub shows the one DNS record to add, pointing it at the server. Apps are paths, so no wildcard is needed.
3. The hub checks DNS until it resolves, then Caddy gets a certificate.
4. Create the owner account: email and password.
5. Optional: email settings for invites and resets (SMTP, or the Studio Apps relay).
6. Pick apps to install. The hub opens the dashboard.

**Support access.** For paid setup and maintenance, the owner adds a support user in the hub with the admin role. Removing that user ends access; no SSH is needed for routine work.

## Security

| Risk | Control |
| --- | --- |
| A browser forges `X-Studio-*` headers | Caddy strips them on every request; apps accept them only from the gateway's network |
| An app reads another account's data | Account comes only from the hub-set header; apps validate it and build paths from it alone; no path from user input |
| A cross-site scripting bug in one app reaches others (shared origin) | Hub session cookie is `HttpOnly`; app cookies scoped to their path; strict Content Security Policy in every app; apps never trust `localStorage` across paths |
| Cross-site request forgery | `SameSite=Lax` cookie plus a CSRF token on every state-changing form and API call |
| Someone claims a fresh server before the owner | One-time setup token, shown only in the provider's console |
| Docker socket access is root-equivalent | Only the runner touches it; fixed job types; images pinned by digest from the Studio Apps registry |
| Password guessing and junk signups | Rate limits per IP and email; email verification on hosted signup; Argon2id hashes |
| Hub signing key leaks | Keys stored outside account folders, rotated automatically; JWTs for hub-to-app calls live for minutes |
| Lost invite and reset emails | Send through the SES-backed relay rather than domains on the Spamhaus list; assisted recovery as the fallback |

## Build order and open questions

1. **Hub core:** `hub.db` schema, accounts, users, roles, grants, sessions, login and the dashboard at `/`. Lift the signup and password code from ephemeralREST.
2. **Gateway:** Caddy config with `forward_auth` to `/_hub/auth`, header stripping, the wildcard certificate on a test domain.
3. **MailStudio retrofit:** base path, header identity, `/_studio/*` endpoints, manifest, app bar. Keep standalone mode working.
4. **Provisioning:** push jobs with retries, the periodic pull sync, lazy per-account migrations.
5. **Runner:** install, update with rollback, routes, backups. Self-hosted first, on the test server.
6. **Bootstrap script and setup wizard;** then cloud-init and a marketplace image.
7. **Hosted signup:** email verification, rate limits, reserved names, plans.
8. **Retrofit the other apps:** LedgerStudio, FormStudio, AstrologyStudio.
9. **Later:** passkeys, OIDC for external apps, the remote agent, DashboardStudio stats.

**Open questions**

- Can one email belong to users in more than one account, with an account picker at login?
- Billing: which plans exist, and does the hub handle payments or link out?
- Off-site backup target for hosted (for example S3-compatible storage), and retention.
- How AstrologyStudio's charts, stored in ephemeralREST, map to Studio accounts.

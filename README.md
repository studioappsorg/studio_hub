# StudioHub

One sign-in, one user list and app management for Studio Apps. StudioHub is the
first app installed on a Studio Apps server: owners manage users and which apps each
can open, and every app trusts it for sign-in.

Design: `docs/StudioHub-Design.md`. Build plan: `docs/StudioHub-Iterations.md`.
Security review: `docs/Security-Review.md`. Hosted beta: `docs/Hosted-Beta-Checklist.md`.
The next phase, a more functional hub (business settings, automations, a live home screen):
`docs/StudioHub-Functional-Design.md` and `docs/StudioHub-Functional-Iterations.md`; progress in
`docs/Build-Status.md`.

## Running it

You need Python 3.12+, Node 22+ and Git. VS Code is recommended.

Open this folder in VS Code, install the recommended extensions and press **F5**. That's all.
F5 does every step in order:

1. creates `.venv` and installs the server and its dev tools into it;
2. installs the web app's packages;
3. starts the server on port 8090 under the debugger (`studiohub serve --dev`), which builds
   the web app, rebuilds it whenever you save, and
4. opens your browser at http://localhost:8090 once the server answers.

Stopping the debugger stops the rebuilding too.

Steps 1 and 2 are skipped when nothing has changed, so later presses of F5 start in a few
seconds. They run again by themselves when `server/pyproject.toml` or `web/package-lock.json`
changes. The setup is `scripts/dev-setup.py`; to start completely afresh, delete `.venv`,
`web/node_modules` and `data`.

Without VS Code:

```sh
python3 -m venv .venv && .venv/bin/pip install -e "server[dev]"
cd web && npm ci && npm run build && cd ..
.venv/bin/studiohub serve          # http://localhost:8090, data in ./data
```

Local data lives in `./data` (ignored by Git). Delete it for a fresh start.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `STUDIOHUB_DATA_DIR` | `./data` | The shared data folder: `_hub/` for StudioHub, then one folder per account |
| `STUDIOHUB_BASE_URL` | `http://localhost:8090` | The hub's public address, used in links in emails |
| `STUDIOHUB_WEB_DIR` | `web/dist` in the repository | The built web app |
| `STUDIOHUB_TRUSTED_PROXIES` | `127.0.0.1` | Proxies whose `X-Forwarded-For` is trusted |
| `STUDIOHUB_HOSTED` | `0` | `1` for hosted Studio Apps: many accounts, each at `<username>.<domain>` (the domain is `STUDIOHUB_BASE_URL`'s), with public signup on the bare domain |
| `STUDIOHUB_SIGNUP_HOST` | (bare domain) | Where hosted signup lives, e.g. `start.getstudioapps.com`, so the bare domain can stay the website |
| `STUDIOHUB_SUPPORT_EMAIL` | (none) | Studio Apps support's address; owners can let support in as an admin from People |
| `STUDIOHUB_STATUS_TOKEN` | (none) | Bearer token for `/_hub/status`, for monitoring |
| `STUDIOHUB_KEY_MAX_AGE_DAYS` | `90` | How often the hub's signing key is replaced |
| `STUDIOHUB_SIGNUP_APPS` | `all` | Apps a new hosted account starts with (the owner gets each app's owner role): `all`, `none`, or slugs like `mail,ledger` |
| `STUDIOHUB_BACKUP_EVERY_HOURS` | `24` | How often each account's app data is backed up; `0` turns it off |
| `STUDIOHUB_BACKUP_KEEP` | `14` | Scheduled backups kept per account (manual ones are kept until deleted) |
| `STUDIOHUB_BACKUP_COMMAND` | (none) | Run after each backup to copy it off the server; `{path}`, `{account}` and `{name}` (the backup folder's name) are filled in, e.g. `rclone copy {path} b2:studio-backups/{account}/{name}`. Settings > Off-site copy writes one for S3-compatible storage, Backblaze B2 or SFTP |
| `STUDIOHUB_DELETE_GRACE_DAYS` | `14` | How long a deleted account can still be kept |
| `STUDIOHUB_JOBS` | `1` | `0` stops the hub pushing changes to apps (for tests) |
| `STUDIOHUB_SMTP_HOST`, `_PORT`, `_SECURITY`, `_USERNAME`, `_PASSWORD`, `STUDIOHUB_MAIL_FROM` | (none) | Mail server for invites and resets; without one, emails go to `_hub/outbox/` |

## Data layout

```
data/
  _hub/
    hub.db        StudioHub's database
    keys/         signing keys, created on first start (0700, files 0600)
    backups/      copies made before migrations and by `studiohub backup`
  <account>/
    <app>/        each app's SQLite files for that account
```

## The gateway

Apps are reached through Caddy, which asks StudioHub about every request to an app path
(`forward_auth` to `/_hub/auth`) and passes the answer on as `X-Studio-*` headers.
**Use Caddy 2.10 or newer.** To try it with the echo app (it shows the headers an app receives):

```sh
python tools/echo_app.py --port 9009 &
.venv/bin/studiohub register-app --manifest tools/echo.manifest.json --upstream http://127.0.0.1:9009 --all
.venv/bin/studiohub caddyfile --site :8000 --hub 127.0.0.1:8090 > Caddyfile
caddy run --config Caddyfile          # then open http://localhost:8000/echo/
```

What an app receives, and must accept only from the gateway's network:

| Header | Value |
| --- | --- |
| `X-Studio-Account` | The account's short name: also its data folder, `/data/<account>/<app>/` |
| `X-Studio-Account-Id` | The account's ID (`acc_…`) |
| `X-Studio-User` | The person's ID (`usr_…`) |
| `X-Studio-Email` | Their email address |
| `X-Studio-Name` | Their name, percent-encoded (names needn't be ASCII) |
| `X-Studio-Role` | Their role in this app: one of the roles in its manifest |
| `X-Studio-Csrf` | The session's CSRF token, for the app's pages to send back as `X-CSRF-Token` |

On an app's `public_paths` (unsubscribe links, webhooks) and for scripts using the app's own
API key on its `api_paths`, only `X-Studio-Account` and `X-Studio-Account-Id` are filled in;
the rest arrive empty, so treat an empty header as absent. The gateway checks `X-CSRF-Token`
on every change from a signed-in person (anything but GET, HEAD and OPTIONS) before the app
sees it, and never lets a browser reach an app's `/_studio/` endpoints.

Apps show the StudioHub bar (app switcher, who's signed in, Sign out) by adding
`<script src="/_hub/bar.js" defer></script>` to their page.

The bar sits above the app's own page, so an app laid out to fill the window should take its
height off. While the bar is shown, `<html>` has the class `studiohub` and the CSS variable
`--studiohub-bar` holds the bar's height (kept exact by `bar.js`), so a full-height layout is:

```css
.shell { min-height: calc(100dvh - var(--studiohub-bar, 0px)); }
```

On its own, outside the hub, the variable is unset and the app fills the window as before.

### MailStudio behind StudioHub

MailStudio 0.9.1 and later (from studioappsorg/mail_studio) runs behind the hub with
`STUDIO_HUB=on`. To try it on your machine:

```sh
# 1. in the MailStudio repository: MailStudio behind the hub
export STUDIO_HUB=on STUDIO_BASE_PATH=/mail STUDIO_GATEWAY_IPS=127.0.0.1 STUDIO_HUB_URL=http://127.0.0.1:8090 \
  MAILSTUDIO_DATA_DIR=../StudioHub/data MAILSTUDIO_BASE_URL=http://localhost:8000/mail
.venv/bin/mailstudio serve --port 8080
# 2. in this repository: register it from its manifest; this prints its credential
.venv/bin/studiohub register-app --manifest http://127.0.0.1:8080/_studio/manifest \
  --upstream http://127.0.0.1:8080 --all
# 3. restart MailStudio with STUDIO_APP_CREDENTIAL=shc_… set (for the user list and version reports)
# 4. here: the gateway; give yourself access in People, then open http://localhost:8000/mail/
.venv/bin/studiohub caddyfile --site :8000 --hub 127.0.0.1:8090 > Caddyfile && caddy run --config Caddyfile
```

Each account's MailStudio data goes in `data/<account>/mail/`, and MailStudio's own main
database (its copy of the people, and API keys) in `data/_apps/mail/`. MailStudio believes `X-Studio-*`
and `X-Forwarded-For` only from `STUDIO_GATEWAY_IPS`, and answers the hub's signed calls at
`/_studio/…`. On a server you don't do any of this: install it from Apps (below).

### LedgerStudio behind StudioHub

LedgerStudio 0.9.17 and later (from studioappsorg/ledger_studio) runs behind the hub the same
way, at `/ledger`, with roles Owner, Bookkeeper and Accountant (read only). A person's role applies
to every set of books in the account. Each account's books go in `data/<account>/ledger/books/`,
and LedgerStudio's own main database (the list of books, its copy of the people, API keys) in
`data/_apps/ledger/`. On a server, install it from Apps.

## Apps asking each other

An app can ask another a question and wait for the answer: Bookings asking Members to hold a
class from someone's pack, say. The app being asked declares what it answers, and for whom, in its
manifest:

```json
"answers": [{"name": "credits.hold", "callers": ["bookings"], "summary": "Hold a class from someone's pack"}]
```

The asking app calls the hub at its internal address with its own credential:
`POST /_hub/api/apps/{app}/accounts/{account}/ask/{other app}/{name}` with a JSON body. The hub
checks that the account uses both apps and that the other app answers that question for this
one, then asks it, signed as the hub with `from` set to the asking app, at
`POST /_studio/accounts/{account}/answers/{name}`. The answer comes back as it is for 2xx, 404,
409 and 422; anything else, or no answer within 10 seconds, is a 502.

## Apps adding their own staff

An app whose staff come and go with its own work, like Bookings' instructors, can add and remove
them itself, without anyone visiting People. With its credential:

- `PUT /_hub/api/apps/{app}/accounts/{account}/people` with `{"name", "email", "role", "by"}`:
  someone new to the account is invited (the usual email, with a link to choose a password) and
  can open this app only, with `role`, one of the app's own roles but never `owner`. Someone
  already in the account is given this app, if they didn't have it. The account's owner and admins
  are left as they are. `by` is the hub id of the person in the app who asked: someone in the
  account who can open the app. The answer: `{"user_id", "status", "invited", "email_problem"}`.
- `DELETE …/people/{user_id}?by=…` takes this app away from them. They keep the account and any
  other apps. 409 for the account's owner and admins, whose access is changed under People.

Both show in the account's history as the app, for the person who asked ("Bookings, for Ada"), and
the app hears about the change as usual (`/_studio/accounts/{account}/users/{id}`).

## Apps asking for more when someone's invited

An app can ask for more in the Add someone box: Inbox asks for the person's mailbox address and
how many domains and addresses of their own they can add. It says so in its manifest with
`"invite_options": true` and answers, signed as the hub:

- `GET /_studio/accounts/{account}/invite-options?person=&email=` with `{"fields": [...]}`. Each
  field has `key`, `label`, `type` (`address`, `number` or `text`), and may have `value`, `hint`,
  `min`, `max`, and for an address `domain` and `domains`. The box sends an address as
  `local@domain`.
- `POST /_studio/accounts/{account}/invite-options/check` with `{"user_id", "values"}`:
  `{"problems": {}}` when it takes them (and holds whatever it must, like the address, for that
  user id), or `{"problems": {key: why}}`.

The hub asks each app the person is given before saving the invite, with the id the person will
have. A problem stops the invite (422, `problems` by app and field) and shows beside the field; an
app that doesn't answer stops it too (503). What the app took is kept with the person and sent with
them, once they've accepted, as `"urn:studioapps:options"` in the user document.

## App addresses

A business can put some of an app's public pages on a name of its own: Members' member area on
`members.swanriveryoga.com` instead of `studio.swanriveryoga.com/members/my`. The app declares
what may go there in its manifest. Only its `public_paths` may, as the name is served outside the
hub's sign-in check (the app's own sign-in, like Members' member sign-in, protects it):

```json
"addresses": [{"name": "members", "summary": "The member area", "root": "/my/", "paths": []}]
```

The name's `/` is the app's `root` (`members.swanriveryoga.com/book` is the app's `/my/book`), and
each of `paths` is served under its own name (`/assets/` at the name's `/assets/`). The app's
`/_studio/` never answers there.

The app asks for a name with its credential at the hub's internal address:

- `PUT /_hub/api/apps/{app}/accounts/{account}/addresses/{name}` with `{"host": "members.swanriveryoga.com"}`.
  409 when it's the hub's own name (or under it), kept for email, or another app or account has it.
- `GET …/addresses` lists them; `POST …/addresses/{name}/check` checks one again now;
  `DELETE …/addresses/{name}` takes it away.

Each answer gives the name's `status` and what to do:

| status | |
| --- | --- |
| `waiting` | For the DNS record (`record`: an A record to this server). The hub checks again every five minutes. |
| `certificate` | It points here: the hub has added it to the shared Caddy, which is getting its certificate. |
| `live` | It answers over https. |
| `problem` | Caddy refused it, or this server's Caddy isn't one the hub manages (`detail` says which). |

Requests on the name reach the app with `X-Studio-Account` and `X-Studio-Account-Id` (whose name
it is), `X-Studio-Address` (the name, so the app knows its `/` is its root), and no other
X-Studio-* headers: nobody is signed in to the hub there. Whenever an app's names change, the hub
tells it with `PUT /_studio/accounts/{account}/addresses` (`{"addresses": [...]}`, as the list
above); an app from before app addresses can answer 404. Owners see every app's names under
Settings > Domain.

## Demo accounts

The **Demo module** (studioappsorg/demo, design in its `docs/Demo-Design.md`) fills every app in an
account with a sample business, for a demo server or a trial account. It's an app like any other,
marked `"demo_module": true` in its manifest; only such an app may use these, with its credential:

| Method and path | Purpose |
| --- | --- |
| `GET /_hub/api/apps/{app}/accounts/{a}/demo` | Is it a demo, where its email goes, which apps have a loader, the last runs |
| `POST /_hub/api/apps/{app}/accounts/{a}/demo/runs` | Load (`"kind": "load"`) or reset (`"reset"`) the sample business; 202 with the run's ID. A person's `apps` maps app slugs to roles; `"default"` is the app's everyday role and `"*"` every app but Demo |
| `GET /_hub/api/apps/{app}/accounts/{a}/demo/runs/{id}` | How a run went: each app loaded, skipped or failed, with the reason |
| `DELETE /_hub/api/apps/{app}/accounts/{a}/demo` | Stop being a demo account (the bar's notice goes; the data stays) |

The job runner carries out one run at a time:

1. **Email goes to a mail sink.** Demo 0.2.0 and later bring their own: Mailpit, inside the Demo
   module's container, which keeps what it's sent and delivers nothing. The run gives its port
   (`own_sink`), and the hub points the account's email (Settings > Email) at the module's
   container. Every run does, so it follows the module when it's updated. Older Demo modules name a
   sink elsewhere (`sink_host`) instead, and nothing happens unless the account already sends
   through exactly that host. A run never points email anywhere else, and its `settings` may not
   include Sending.
2. **Only into an empty account.** On the first load every app with a loader is asked
   `GET /_studio/accounts/{a}/demo` and must answer `{"empty": true}`; the account is then backed up
   (a manual backup, kept until deleted).
3. **The hub's parts:** business settings (any section but `sending`) and the demo people, with the
   published password and their app access, active at once and never sent an invite. They're marked
   as demo people, so they can't change their password; a real person with the same email is left alone.
4. **Each app's part,** in order (Contact, Ledger, Members, Bookings, Forms, Campaign, Pages, Groups,
   Inbox, then any others): `POST /_studio/accounts/{a}/demo/load` with its document plus
   `business` (name, time zone, currency), `people` (scenario key → user ID), `refs` (`"<app>.<key>"`
   → the ID an earlier app made) and `replace`. It may take up to 10 minutes (other calls get 10
   seconds), and the hub's other jobs wait meanwhile. It answers `{"ids": {key: id}, "counts": {…},
   "warnings": […]}`. One app failing doesn't stop the others; the run is then `partial`.
5. The account becomes a demo account: the StudioHub bar shows the run's `notice`
   ("Demo · resets daily at 2:00").

A reset is the same run on a demo account: no emptiness check or backup, and each app gets
`"replace": true`, emptying its own data for the account before loading, so dates are worked out
afresh. Visitors sign in as everyday users, so the apps' own rule (critical settings are Owner-only)
keeps them away from email, domains and people.

**An app with a loader** declares `"demo": {"format": 1}` in its manifest, answers the two
`/_studio/…/demo` calls above (signed by the hub, like the other `/_studio` calls), and documents
its format in its own `docs/demo-format.md`. Its loader writes straight to its own databases in one
transaction, with the dates it's given, sends nothing (no email, webhooks or events), refuses unless
the account is empty or `replace` is set, and is tested in its own repo with a copy of its document.

## Moving an app's own logins over

When an app is turned on for an account, StudioHub asks it for any logins it kept itself and
moves them over: each becomes a StudioHub user with access to that app (merged with an existing
user who has the same email), the owner and admins are emailed the list, and each person is
emailed a link to choose a StudioHub password. Once they have, the app deletes the old login.

To bring a self-installed app's existing data into an account first:

```sh
studiohub adopt-data --app mail --account acme-bakery --from /old/mailstudio/data
studiohub register-app --manifest http://127.0.0.1:8080/_studio/manifest \
  --upstream http://127.0.0.1:8080 --account acme-bakery
```

## Backups, exports and deleting accounts

Each account's app data (`data/<account>/`) is backed up daily to `_hub/backups/<account>/`:
databases through SQLite's online backup API, so every copy is consistent while apps keep
working, and other files as they are. Owners can restore one account from Backups (under Server on a self-hosted hub)
(a backup of the current state is made first) and download everything as a zip, which
`studiohub import-account --file <zip>` turns back into the same account on another hub,
people's passwords included. `studiohub backup-account` and `export-account` do the same
from the command line. Deleting an account switches its apps off at once and deletes it for
good after the grace period, unless the owner keeps it.

## Installing and updating apps (the runner)

On a server where the hub can reach Docker (`/var/run/docker.sock` mounted into its container),
owners install, update and remove apps from Apps, picking from the catalog
(`STUDIOHUB_CATALOG`). The runner does one job at a time and logs each step:

- **Only trusted images:** from `STUDIOHUB_REGISTRY`, pinned by digest (`…@sha256:…`), and
  checked by `STUDIOHUB_IMAGE_VERIFY_COMMAND` (for example `cosign verify --key … {image}`) when set.
- **Updates start the new version beside the old one** and switch Caddy over only once it's
  healthy; a version that isn't healthy is removed and the old one carries on.
- **Routes live in the hub's site file in the server's shared Caddy** (`STUDIOHUB_EDGE_SITES`):
  after every change the hub rewrites `studiohub.caddy`, has Caddy check the whole configuration,
  then reloads it. If Caddy refuses, the old file is put back, so other apps never notice.
- **Removing an app keeps its data.** `update-hub` starts the new StudioHub, switches Caddy to
  it once healthy, then the old one stops.

From the command line: `studiohub install-app|update-app|remove-app --slug … [--image …] --wait`,
`studiohub update-hub --image …`, `studiohub reload-routes`.

| Variable | Meaning |
| --- | --- |
| `STUDIOHUB_REGISTRY` | Where images may come from, e.g. `ghcr.io/studioappsorg/` |
| `STUDIOHUB_IMAGE_VERIFY_COMMAND` | Run before using an image; `{image}` is filled in |
| `STUDIOHUB_CATALOG` | JSON file: `[{slug, name, description, version, image, port, env}]`; `env` values may use `{public_url}` and `{slug}` |
| `STUDIOHUB_CATALOG_URL` | Where the catalog is published; fetched into `STUDIOHUB_CATALOG` (see "The app catalog") |
| `STUDIOHUB_CATALOG_EVERY_HOURS` | How often it's fetched again (default `6`) |
| `STUDIOHUB_APP_UID` | Apps get users of their own, numbered from the one after this (default `10001`) |
| `STUDIOHUB_EDGE_SITES` | The shared Caddy's `sites/` folder inside the hub's container, e.g. `/edge/sites` |
| `STUDIOHUB_HOST_EDGE_SITES` | The same folder on the server, e.g. `/opt/studioapps/edge/sites` (for `update-hub`) |
| `STUDIOHUB_EDGE_CONTAINER` | The shared Caddy's container (default `studioapps-edge`) |
| `STUDIOHUB_CADDY_SITE` | The hub's address in its site file: `http://<server IP>`, then the domain (default `:80`) |
| `STUDIOHUB_CADDY_EXTRA` | A file of lines for inside the site block (a `tls` block, say) |
| `STUDIOHUB_HUB_UPSTREAM` | Where Caddy reaches the hub (default `127.0.0.1:8090`; `studiohub-app:8090` on a server) |
| `STUDIOHUB_DOCKER_SOCKET`, `STUDIOHUB_DOCKER_NETWORK` | Docker's socket and the network everything shares (default `studioapps`) |
| `STUDIOHUB_HOST_DATA_DIR` | The data folder's path on the server, for mounting into apps |
| `STUDIOHUB_GATEWAY_IP` | The shared Caddy's address, which apps trust (default `172.31.250.2`) |

## The app catalog

Apps lists what can be installed from the catalog, a JSON file the hub fetches from
`STUDIOHUB_CATALOG_URL` (the bootstrap uses `https://getstudioapps.com/catalog.json`) every
`STUDIOHUB_CATALOG_EVERY_HOURS` (6), and whenever an owner presses **Check for new apps and
versions**. An entry is offered only if its image passes the install checks: from
`STUDIOHUB_REGISTRY` (the bootstrap uses `ghcr.io/studioappsorg/`) and pinned by digest. If nothing in a
fetched catalog passes, the hub keeps the one it had.

The catalog lives in this repository, `catalog/catalog.json`. To publish an app version:

1. Release the app (in Campaign: Actions → Release → Run workflow with `0.10.0`, or push the tag
   `v0.10.0`). Its release workflow pushes the image to GHCR and writes the digest in the run's summary.
   `scripts/catalog-entry.sh ghcr.io/studioappsorg/campaign:0.10.0` prints the same.
2. **Make the GHCR package public** the first time (GitHub → Packages → campaign → Package
   settings → Change visibility). Servers pull images without signing in.
3. Put the `version` and `image` in `catalog/catalog.json`, and upload the file to the catalog
   address. Hubs offer the update within six hours, or at once with the button.

```json
{"slug": "mail", "name": "Campaign", "description": "…", "version": "0.10.0",
 "image": "ghcr.io/studioappsorg/campaign@sha256:…", "port": 8080,
 "env": {"CAMPAIGN_BASE_URL": "{public_url}/{slug}"}}
```

### Updating StudioHub itself

The catalog also names the newest StudioHub, in an entry with the slug `_hub` and `"kind": "hub"`
(hubs before 0.1.4 leave it out, since they reserve that slug):

```json
{"slug": "_hub", "kind": "hub", "name": "StudioHub", "version": "0.1.4",
 "image": "ghcr.io/studioappsorg/studiohub@sha256:…", "notes": "One line on what's new (optional)"}
```

Its image passes the same checks as an app's. On a self-hosted server, Apps shows the
running version and, when the catalog has a newer one, an **Update StudioHub** button. The owner
also chooses what happens when there's a new version:

- **Tell me, and I'll update it here** (the default): the Apps screen says it's ready.
- **Update it automatically:** the hub starts the update when it next checks the catalog (and at
  once, when the choice is made and a newer version is there). An update that fails isn't retried
  on its own for that version; the button can still try it.

Either way the update works as `studiohub update-hub` does: the new StudioHub starts beside this
one, Caddy switches to it once it's healthy, and the old one stops. Apps and sign-ins carry on,
and a version that isn't healthy is removed while the old one keeps running. Hosted Studio Apps
is updated by its operator, never by itself.

To publish a StudioHub version: release it (Actions → Release → Run workflow), then put its
`version` and `image` (from the run's summary) in the `_hub` entry. A hub older than 0.1.4 is
updated once from the command line (`studiohub update-hub --image …`); from 0.1.4 on, from the
Apps screen.

Installing starts the app on the `studioapps` network as a user of its own, gives it the whole data
folder (it uses `<account>/<app>/` for each account and `_apps/<app>/` for itself; `_hub` is
the hub's alone), waits for its
`/_studio/health`, registers it from its `/_studio/manifest`, turns it on for every account,
gives each account's owner the app's owner role, and adds its route. The hub makes
`<account>/<app>/` and `_apps/<app>/` belong to that app's user alone, so no app can read
another's data. Apps installed by a StudioHub before 0.9.5 all shared one user; each is moved to
its own a couple of minutes after the hub is updated, and is away for a few seconds meanwhile.
Account exports and backups hold `<account>/`; `_apps/<app>/` isn't in them.

## Installing on a server

On a fresh Ubuntu or Debian server:

```sh
curl -fsSL https://getstudioapps.com/hub | sudo bash
```

`install/bootstrap.sh` installs Docker, then the server's **shared Caddy**: the `studioapps`
command from [studio-edge](https://github.com/studioappsorg/studio-edge), pinned to the version
and SHA-256 it was tested with, which runs one Caddy (2.10) on ports 80 and 443 for every Studio
app on the server. StudioHub goes in `/opt/studioapps/studiohub`, on the `studioapps` network, and
adds its own site to that Caddy. Then it prints a one-time setup code, also kept in
`/opt/studioapps/studiohub/setup-code`. Add `--dry-run` to see what it would do, and `--email` to
give Let's Encrypt an address. For a VPS with no SSH at all, paste `install/cloud-init.yaml` into
the provider's "user data" box.

Other Studio apps can share the server: each adds its own site to the same Caddy, and the order
they're installed in doesn't matter. `studioapps sites` shows what the Caddy serves.

```
/opt/studioapps/
  edge/          the shared Caddy (studio-edge): sites/studiohub.caddy, sites/<other app>.caddy, …
  studiohub/     compose.yml, data/ (hub.db, keys, account folders), setup-code
```

Everything else happens in the browser at `http://<server IP>/`:

1. **Setup code** — proves you own the server. Without it nobody else can claim a fresh install.
2. **Address** — enter something like `studio.yourbusiness.com`. The hub checks that the name
   points at this server (and shows the DNS record to add if not), saves it to
   `/data/_hub/settings.env`, points its site in the shared Caddy at the name (Caddy fetches the
   certificate), restarts itself and moves you to `https://` with the code carried in the link.
   The IP address then sends visitors on to the name. You can skip this and stay on the IP address.
3. **Account** — your business and your owner login.

Owners can set up outgoing email later under **Account → Email**. A test email is sent before the
settings are saved. Values in `settings.env` override the environment, so the wizard's choices
survive container updates.

## Hosted mode

With `STUDIOHUB_HOSTED=1` and `STUDIOHUB_BASE_URL=https://getstudioapps.com`:

- `getstudioapps.com` (and `www.`) shows the signup page. Signing up creates the account and
  emails the owner a link to `https://<username>.getstudioapps.com/invite/…`, where they choose
  a password: that also confirms their email. A hidden field and a limit of 5 signups an hour
  per address and per email keep bots out.
- Each account's address shows its own sign-in and dashboard; sessions are host-only cookies,
  so one account's session is never sent to another's address, and the hub checks the
  account even if one is.
- Apps run as one shared install each. Give MailStudio a per-account address with
  `MAILSTUDIO_BASE_URL=https://{account}.getstudioapps.com/mail`.
- Caddy needs a wildcard certificate for `*.getstudioapps.com`, which takes a DNS challenge:
  build Caddy with your DNS provider's module (for example `caddy-dns/cloudflare`), run the shared
  Caddy with that image (`STUDIOAPPS_EDGE_IMAGE=… studioapps edge ensure`), set
  `STUDIOHUB_CADDY_SITE="*.getstudioapps.com, getstudioapps.com"`, and put the `tls` block for the
  DNS provider in `STUDIOHUB_CADDY_EXTRA`. Caddy sets `X-Forwarded-Host` itself and drops one sent
  by a browser.

## Checks

**Terminal → Run Task… → check: everything**, or:

```sh
cd server && ruff check . && ruff format --check . && mypy studiohub && pytest -q
cd ../web && npm run typecheck && npm run build
shellcheck install/*.sh
```

The tests that need a real Caddy (`test_gateway_live`, `test_runner_live`, `test_edge`) run when
`caddy` is on your PATH and are skipped otherwise.

The whole server, for real, on a throwaway VM (it takes over ports 80 and 443 and `/opt/studioapps`):
`bootstrap.sh` with the shared Caddy, another app beside the hub, an app behind the hub's sign-in,
and the forwarded-address checks:

```sh
docker build -f server/Dockerfile -t studiohub:test .
sudo install/server-test.sh --image studiohub:test --edge-script ../studio-edge/edge.sh
sudo install/server-test.sh --image studiohub:test --edge-script ../studio-edge/edge.sh --app-first
```

MailStudio installed from the catalog and used through the hub's sign-in (`--pull` with images
pinned by digest from GHCR tests the download too):

```sh
sudo install/mail-test.sh --hub-image studiohub:test --mail-image mailstudio:test --edge-script ../studio-edge/edge.sh
```

MailStudio and LedgerStudio installed side by side from the catalog, and each used through the
hub's sign-in:

```sh
sudo install/apps-test.sh --hub-image studiohub:test --mail-image mailstudio:test \
  --ledger-image ledgerstudio:test --edge-script ../studio-edge/edge.sh
```

## Project layout

```
server/          Python 3.12, FastAPI, SQLite (plain SQL, no ORM)
  studiohub/     app.py (factory), cli.py, config.py, db.py (connections, migrations),
                 keys.py (signing keys), install.py (first start), api/ (routers under /_hub)
  tests/
web/             Preact + TypeScript, built with esbuild into web/dist. The shared look (toolbar,
                 side panels, settings locks, theme) is @studioapps/ui from studioappsorg/studioapps-common
.vscode/         Debug configuration, tasks and settings
```

The screens sit in the same shell as the apps: the logo top left, one toolbar (Home, People,
Apps, and Server or Backups), *Needs attention* on the left and *About this screen* on the right.
Addresses from 0.1 (`/account/…`) redirect to their new places.

Conventions follow MailStudio: plain words in the UI, RFC 9457 problem details for
errors, prefixed IDs (`acc_…`, `usr_…`), Ruff, mypy strict, synchronous handlers.

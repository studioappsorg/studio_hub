# StudioHub — Functional Hub Iterations

Studio Apps · Gavin Melhuish · 5 Dec 2026
Companion to `StudioHub-Functional-Design.md` (agreed 5 Dec 2026). Section numbers (§) refer to that doc.

Eleven iterations (F0–F10) take StudioHub from 0.1.4 to a hub that holds the business's details, joins the apps up, shows what needs attention, and is easy to run and trust. Each iteration ends with something that runs and can be tested on the test server, in hub mode **and** with every changed app standalone.

---

## Ground rules (every iteration)

- **Standalone first.** Every app change is tested twice: behind the hub, and standalone with `STUDIO_HUB=off` from one press of play in VS Code. In standalone mode the app's own screens must still do the whole job (design §1).
- **Hub-only iterations ship alone.** Where an iteration needs app changes, the hub side ships first and tolerates apps that haven't been updated yet (contract 1). No release depends on every app moving at once.
- **Repos and branches.** Each repo gets a version branch (e.g. `0.2.0-Dev`) and a pull request into main, then a tag (`v0.2.0`) and a GHCR image from the release workflow. Catalog updates go in their own `catalog-…` branch, as now.
- **Hub versions.** F0 is 0.2.0, F1 is 0.3.0, and so on up to F10 at 0.12.0. Apps bump their minor version when they adopt contract 2 features.
- **Shared code** lives in `studioappsorg/studioapps-common`:
  - **Python:** `studioapps.settings`, `.mail`, `.auth` and `.customers`, in `python/`, installed with pip from a git tag (`…@v0.1.0#subdirectory=python`).
  - **npm:** `@studioapps/ui`, in `ui/`. Its packed `.tgz` file is attached to each GitHub release and installed from that address.

  No registry and no token are needed. Each repo pins an exact version. A change there is released before the repos that use it.
- **Checks.** pytest, ruff, mypy (strict) and shellcheck stay clean. The web app builds with no TypeScript errors. axe reports no serious accessibility issues on new screens.
- **Usability check.** Every new screen is checked against design §3.6 before the iteration is done:
  - plain words;
  - an empty state with a next step;
  - one main action;
  - errors that say what to do;
  - 15 px text;
  - AA contrast in both themes;
  - works at 200% zoom and on a narrow screen.
- **Docs.** `docs/Build-Status.md` gets each iteration's "how it was tested". These two docs go into `studio_hub/docs/` in F0.

---

## Phase A — Foundations (hub only)

### F0: Shared UI kit and the two-panel shell — hub 0.2.0

Goal: StudioHub looks and works like the apps. Logo top left, one toolbar, the two side panels, and a common kit the apps can adopt later.

**studioapps-common 0.1.0**
- [ ] New repo `studioappsorg/studioapps-common`. MIT licence and CI. On a tag, the release workflow creates a GitHub release with the packed `@studioapps/ui` `.tgz` attached
- [ ] `@studioapps/ui` 0.1.0, extracted from Ledger and Campaign:
  - toolbar (logo, sections, menus, counts, name menu)
  - `SidePanel` and `Splitter` (from Ledger's `panels.tsx` and `splitter.tsx`): resizable, foldable, remembered per person
  - cards, fields, selects, tables, buttons, notices, empty state, page header, loading
  - `SettingsGate`: Settings shown greyed out with "Only owners can change settings. Ask {owner}." (§3.5)
  - `LockedField`: two lock styles, "Owner only" and "From StudioHub" (§3.5)
  - `ConfirmDangerous`: says what will happen, then type the name to confirm
  - theme: linen light and navy dark, with the dark-theme blue contrast fixed
- [ ] Python package skeleton `studioapps` (namespace) with empty `settings`, `mail`, `auth` and `customers` modules, versioned 0.1.0, so the apps can pin it from F2

**StudioHub**
- [ ] Web app moves onto `@studioapps/ui`
- [ ] New toolbar: Home, People, Apps, Automations, Business, History, Server, ? (§3.3)
  - Sections not built yet are hidden, never shown empty
  - People with the account role User see Home and ? only
- [ ] Left panel "Needs attention" with today's hub items:
  - an update is ready
  - no backup for 2 days
  - invites not accepted after 7 days
  - recovery requests waiting
  - an app not responding (from the existing install log until F3)
- [ ] Setup checklist at the top of the left panel: business details, sending email, first app, invite your team, backups. Steps not built yet link to the current screen
- [ ] Right panel shows help for each screen, and "at a glance" for a selected person or app
- [ ] Existing screens moved under the new sections (`/account` → `/people`, `/account/apps` → `/apps`, etc.), with the old addresses redirecting
- [ ] Narrow screens: the panels fold into toolbar buttons, and the left panel's count shows on its button
- [ ] Design and iterations docs added to `docs/`

Done when: the hub opens to the new Home with both panels. Folding and widths survive a reload. Every existing screen is reachable from the toolbar, old links still work, and the 0.1.4 tests pass unchanged apart from addresses. Someone with the account role User sees only Home and help.

---

### F1: Contract 2 groundwork, History and signed-in devices — hub 0.3.0

Goal: the hub understands contract 2 apps, keeps a record of every change, and people can see and end their sessions. Also the Member → User rename.

- [ ] **Manifest:** parse the contract 2 fields (`uses_settings`, `events`, `actions`, `stats`, `search`, `attention`, `customer_paths`, role defaults) into typed models. Contract 1 manifests still load
- [ ] **Events endpoint** accepts the contract 2 body (`id`, `occurred_at`, `actor`, `data`, `caused_by`) as well as today's `{type, account, payload}`:
  - repeats are ignored by the app's event `id`
  - new `events` columns: `app_event_id`, `occurred_at`, `caused_by`, `feed_text`
- [ ] **Role rename:** a migration changes `account_roles.role` from `member` to `user` and rebuilds the CHECK constraint. Code, screens and emails are updated. Role names come from settings, with defaults (§3.7)
- [ ] **History (audit log):**
  - the `audit` table
  - entries written by every existing change: sign-ins and failed sign-ins, invites, roles, access, installs and updates, backups, restores, exports, support access, settings, the email server, ownership hand-over
  - the History screen: filter by person, kind and date; CSV export; secrets never written
- [ ] **Signed-in devices:**
  - shown under the name menu: browser and system from the user agent, first and last seen, end one or all others
  - on each person's page for admins
  - ending a session triggers the existing `revoke_sessions` job
- [ ] **New-device email** ("Was this you?"), on by default for owners and admins
- [ ] **Housekeeping:** History older than 1 year is removed nightly

Done when:
- a contract 2 test manifest registers and its declarations appear in `GET /_hub/apps`;
- an app event sent twice is stored once;
- every change in the hub shows on History with the right person;
- the CSV opens in a spreadsheet;
- ending a session on one browser signs that browser out on its next click, including inside an app;
- an existing member is a User after upgrading and keeps their access.

---

## Phase B — Shared business details

### F2: Shared business settings and email — hub 0.4.0, Campaign and Ledger

Goal: the business's details are entered once, every app that uses them shows them, and app emails go out one way. Each app still keeps its own settings for standalone use.

**studioapps-common 0.2.0**
- [x] `studioapps.settings`:
  - section definitions and validation for profile, branding, regional, tax, sending, website and roles (§5.1)
  - a settings table for apps, with a `source` column (`app` or `hub`)
  - the read/write API apps use for their own screens
- [x] `studioapps.mail`: send through SMTP, the Studio Apps relay or a provider; plain text and HTML; a queue with retries
- [ ] `SettingsSection` UI component: renders a section's fields, with both lock styles (not built: the hub has its own section cards, and Campaign and Ledger don't use the kit yet)

**StudioHub**
- [x] `account_settings` table and `accounts.settings_version`
- [x] **Business** screens, one card per section:
  - logo upload, with light and dark versions and a square icon
  - live previews of a sample invoice and email
  - role names, with "Reset to default"
- [x] Per-area admin permission (owner-only by default for sending and tax), shown in the People section
- [x] Push: a `settings` job to each app that declared the section. Pull: `GET /_hub/api/apps/{app}/accounts/{a}/settings?version=`
- [x] **Joining with settings (§5.4):**
  - when an app is turned on, the hub asks for the app's values
  - it offers them for empty sections, and shows a side-by-side choice where they differ
  - nothing is changed until the owner confirms
- [x] Public brand files at `/_hub/brand/{account}/…`
- [x] **Sending:**
  - `POST /_hub/api/apps/{app}/accounts/{a}/mail`
  - goes to Campaign's Notifications when Campaign is installed, otherwise plain text with the account's sending settings
  - one mail log with failures shown in Needs attention
  - "Send a test" button
- [ ] **Hosted:** the Sending card lists the DNS records for the customer's domain, and sets them through the Cloudflare API where the domain is on Cloudflare (waits for the SES relay)
- [x] The server mail (`/account/email`) becomes the fallback when an account has no sending set up

**Campaign** (first app)
- [x] Settings screen moves to `studioapps.settings` and `SettingsSection`. Standalone it is unchanged in what it can do
- [x] Settings shown greyed out to non-owners (`SettingsGate`)
- [x] Manifest: `contract: 2` and `uses_settings: [profile, branding, regional, sending, roles]`
- [x] `PUT /_studio/accounts/{a}/settings` and `GET …/settings`. Hub values are stored marked "from StudioHub"
- [x] Notifications accept messages handed over by the hub
- [x] Bulk sending uses the shared `sending` section by default, with its own provider as an option

**Ledger**
- [x] The same settings move, with `uses_settings: [profile, branding, regional, tax, sending, roles]`
- [x] The hub's values become the defaults for new books. Existing books keep their own entity details and say so on screen
- [x] Invoice and statement emails go through the hub in hub mode, and use Ledger's own sending standalone
- [x] Settings, currently shown to everyone with some parts owner-only, moves to `SettingsGate`: the whole screen is owner-only and greyed out for others

Done when:
- **Hub mode:**
  - changing the business name in the hub shows in Campaign and Ledger within seconds, and both show the field locked with "Change in StudioHub";
  - an app that was offline catches up on restart;
  - a Ledger invoice email arrives branded through Notifications, and as plain text with Campaign removed;
  - a non-owner sees Settings greyed out in both apps.
- **Joining:** turning Ledger on for an account that already has different details offers the side-by-side choice.
- **Standalone:** both apps' settings screens work as before.
- **Leaving the hub:** with `STUDIO_HUB=off`, the last hub values become editable.

---

### F3: Health, logs, backups and server settings — hub 0.5.0, Ledger

Goal: the owner can see that everything's running, read an app's log without SSH, and change the domain, server mail, backups and updates after setup. Backups become complete.

**StudioHub**
- [x] **Health:**
  - check each app every minute (`/_studio/health`, plus Docker state, restarts, memory and CPU on self-hosted and dedicated)
  - `app_health` table; "Not responding" after 3 failures in a row
  - an email after 15 minutes down
- [x] **Apps screen:**
  - a coloured dot and word per app (Running, Not responding, Updating)
  - version, 7-day uptime, last error, the checks the app reported
  - per-account problems (e.g. `migration_failed`)
- [x] **Logs** (self-hosted and dedicated only):
  - last 500 lines, with download
  - secret patterns masked
  - read-only through the runner; no command execution
- [x] **Server screen** (owner, self-hosted only):
  - **Domain change:** DNS check, certificate, switch-over, then a new runner job `reconfigure_app` recreates each app with its new base URL. The old domain redirects for 30 days, and the change can be undone within 30 days. The screen warns that passkeys need adding again
  - **Server mail:** the current email screen, plus "Send a test" and the relay option
  - **Backups:** how often, how many to keep, and an off-site target (S3-compatible, Backblaze B2, SFTP) with "Test". `STUDIOHUB_BACKUP_COMMAND` stays as Advanced
  - **Updates:** automatic or notify only, for the hub and per app, with an update window
  - **Support access** moves here
- [x] Settings from environment variables move into `server_state`. An environment variable still wins, and the screen shows "set on the server" (kept in `_hub/settings.env` instead; see Build-Status)
- [x] Server backups also include `/data/_apps/` and `/data/_hub/`

**Contract 2 rule, starting with Ledger**
- [x] Ledger moves its list of books into `/data/<account>/ledger/`, with a one-time migration that runs on first open. `_apps/ledger/` keeps only install-wide data
- [x] Ledger's health reports `checks` (database, disk, sending)

Done when:
- stopping an app's container shows it Not responding within 3 minutes, plus an Attention item, then an email at 15;
- its log shows in the hub with a test password masked;
- the domain changes from `studio.acme.test` to `studio.acme2.test`, apps work at the new address, and the old address redirects;
- an off-site test upload succeeds;
- an account restored from backup lists all its Ledger books;
- Ledger standalone still finds its books after the migration.

---

## Phase C — The home screen

### F4: Live home: figures, activity, needs attention — hub 0.6.0, all five apps

Goal: Home shows figures from each app, what's happened, and what needs doing, filtered to what each person may see.

**StudioHub**
- [x] `app_stats` cache: fetched every 10 minutes, and when Home opens if older than 2 minutes. A slow or broken app shows its tile without figures
- [x] App tiles with up to two figures each, chosen by the person from those their role allows
- [x] Recent activity from feed events (§7.2): the last 50, linked, filtered by access and event roles, kept 90 days
- [x] **Needs attention:**
  - app items from `…/attention?user=` (cached 2 minutes) merged with the hub's items, by level
  - dismiss for a day; an item comes back if its count goes up
- [x] `GET /_hub/me/home`: one call for tiles, attention and activity
- [x] Contract 2 JWT claim for the user and their app role on stats, attention and search calls

**Each app** (Campaign, Ledger, Forms, Timekeeper, Pages)
- [x] Declare `stats` with roles, and `feed` events with summaries
- [x] `GET …/stats` and `GET …/attention?user=`, built on the same queries as the app's own home screen. Ledger reuses its "Needs doing" panel query
- [x] Send contract 2 events for the declared feed events, using the same event code as its webhooks

Suggested first figures and attention items:

| App | Figures | Needs attention |
|---|---|---|
| Campaign | Sent this month, subscribers | Bounces and complaints, drafts scheduled today |
| Ledger | Owed to you, cash this month | Overdue invoices, items in Inbox, bank to reconcile |
| Forms | New answers this week | Unread answers |
| Timekeeper | Bookings today, this week | Bookings waiting for approval |
| Pages | Visits (no orders: sales come from Ledger; built: visits this week, messages, pages live, sites) | Comments waiting (later, from Forms; built: unread messages) |

Done when:
- an owner sees figures from all five apps;
- a Ledger Accountant sees Ledger's figures but no Campaign tile without Campaign access;
- a Forms User sees unread answers;
- a paid invoice appears in activity within a minute;
- stopping one app leaves Home working with that tile blank;
- each app's own home screen is unchanged standalone.

---

### F5: Search everywhere — hub 0.7.0, all five apps

Goal: one search box, Ctrl/Cmd + K, across every app the person can open, on Home and inside every app.

- [x] `GET /_hub/me/search?q=`: fans out in parallel with an 800 ms limit, merges results grouped by app, and adds hub items (people, teams, settings pages, automations, "Open Ledger")
- [x] Search palette ~~in `@studioapps/ui`~~ served by the hub (`/_hub/search.js`), used on Home and in `bar.js`, so Ctrl/Cmd + K works inside every app behind the hub (not in rich-text editors; "/" too)
- [x] Keyboard: arrows, Enter opens, Esc closes. Recent searches are kept in the browser only
- [x] **Each app:** `GET …/search?q=&user=&limit=`, filtered by the person's role and sharing code with the app's own search box:
  - Campaign: campaigns, lists, subscribers
  - Ledger: invoices, bills, contacts, items
  - Forms: forms, answers
  - Timekeeper: bookings, services, customers
  - Pages: pages, posts (no orders: sales come from Ledger)

Done when:
- typing a customer's name finds their invoice, booking and form answer in one list;
- a person without Ledger access never sees Ledger results;
- a slow app (test delay of 2 s) doesn't hold up the others;
- Ctrl/Cmd + K works inside Campaign behind the hub.

---

## Phase D — Joining the apps up

### F6: Automations engine — hub 0.8.0, all five apps

Goal: when something happens in one app, the hub runs steps in others, reliably and visibly.

**StudioHub**
- [x] Tables: `automations`, `automation_steps`, `automation_runs`, `automation_run_steps`
- [x] Engine:
  - match events to automations, and check conditions
  - create runs, with steps as jobs using the existing retry and back-off
  - `Idempotency-Key: <run>:<step>` on every call
- [x] Placeholders `{{event…}}` and `{{steps.<name>…}}` with the `default`, `lower` and `date` filters, checked against the action schemas when saved
- [x] Built-in actions: `email.send`, `webhook.post` (private addresses blocked; HTTPS only on hosted), `wait` (up to 30 days), `notify`
- [x] Guards:
  - `caused_by` loop check, and depth 3
  - 500 runs an hour per account
  - pause one automation, or all
- [ ] **Permissions:** the author's app roles are checked when saved and when run. Apps show the author as "by automation: {name}"
- [x] **Automations screen** (hub 0.8.1):
  - each automation drawn as app icons joined by arrows, with a plain sentence beside it
  - an editor that is a form per step
  - "Test with a sample", using the event's example from the manifest
- [ ] **Run history:**
  - each step's input, output and error in the right panel
  - "Retry from this step" and "Skip"
  - failed runs appear in Needs attention
  - runs kept 90 days
- [x] `GET /_hub/automations/catalog`: every event and action available, with schemas

**Each app**
- [ ] Declare `actions` with JSON Schemas and `events` with example payloads
- [ ] `POST …/actions/{action}` backed by the same code as the app's public API. Idempotency keys are stored for 7 days
- [ ] Standalone: outgoing webhooks send the same contract 2 event body (§6.8)
- [ ] Minimum actions:
  - **Campaign:** `list.subscribe`, `contact.suppress`, `notification.send`, `series.enrol` (once Series exists)
  - **Ledger:** `invoice.create` (with `source`: the booking or order it's for), `invoice.send`, `payment.record`
  - **Forms:** `response.get`
  - **Timekeeper:** `booking.create`, `booking.cancel`
  - **Pages:** none yet (Pages is the entry point: a purchase made on a site is invoiced by Ledger, so sales come from Ledger)
- [ ] Minimum events:
  - **Ledger:** `invoice.paid`
  - **Forms:** `response.received`
  - **Timekeeper:** `booking.created`, `booking.cancelled` (no `booking.paid`: payments are kept in Ledger only, and "booking paid" is Ledger's `invoice.paid` with the booking as its `source`)
  - **Pages:** `message.received` (a visitor's message from a site's contact form)
  - **Campaign:** `subscriber.unsubscribed`

Done when:
- a hand-built automation "Form answer → subscribe in Campaign" runs end to end;
- stopping Campaign mid-run leaves the run retrying, and it completes once Campaign is back, with no duplicate subscriber;
- a step that always fails shows on Needs attention, and "Retry from this step" works after fixing it;
- a loop between two automations stops at depth 3;
- an admin without Ledger access can't save a Ledger step.

---

### F7: Recipes — hub 0.9.0

Goal: owners switch on the common joins with one click, see what they'll do first, and never get duplicates with apps' own links.

- [ ] Recipe definitions in the hub (§6.5), offered only when their apps are installed:
  - Website sale
  - New booking
  - Booking paid
  - Form answer to contact
  - Unsubscribe everywhere
  - New member and Course completed, once Members exists
  - Until Contact exists, the Contact steps are left out and recipes match people by email
- [ ] Preview before switching on: the recipe runs against a sample event in a dry run, and the screen shows what each app would do
- [ ] Switching on creates an ordinary automation the owner can edit, marked with its recipe
- [ ] Direct links: when a recipe overlaps an app's own link (e.g. Forms' "add to Campaign list"), the hub offers to switch the link off in the app. The app shows its link with a note that a hub automation does the same job
- [ ] Setup checklist gains "Connect your apps" once two apps are installed

Done when:
- "Website sale" with Ledger and Campaign turns a paid online invoice into a branded receipt and a subscriber, once each, including when Ledger's `invoice.paid` is sent twice;
- "Form answer to contact" switched on turns off Forms' own Campaign link after the owner agrees;
- Forms standalone still uses its own link.

---

## Phase E — People and security

### F8: Teams — hub 0.10.0

Goal: give a group of people the same apps in one go.

- [ ] Tables: `teams`, `team_members`, `team_grants`
- [ ] Effective role: the highest of the direct role and every team's role, by manifest order. This is pushed to apps like any access change
- [ ] **People screens:**
  - a Teams tab
  - a team page with its apps and roles and its people
  - each person's page shows where each role comes from ("Ledger: Bookkeeper, from team Accounts")
- [ ] Invites can add the new person to teams
- [ ] History records team changes
- [ ] Search finds teams

Done when:
- adding a person to a team gives them its apps within seconds;
- removing them takes the apps away unless they have them directly or from another team;
- a person in two teams with different Ledger roles gets the higher one.

---

### F9: Two-step sign-in and passkeys — hub 0.11.0, studioapps-common 0.3.0

Goal: stronger sign-in for the hub, with the same code available to apps' standalone logins.

**studioapps-common**
- [ ] `studioapps.auth`:
  - TOTP set-up and checking
  - 10 recovery codes (shown once, stored hashed)
  - WebAuthn passkey registration and sign-in (`webauthn` package)
  - UI components for the Security screen and the sign-in steps

**StudioHub**
- [ ] Tables: `mfa_factors`, `recovery_codes`, and `accounts.mfa_policy`
- [ ] Name menu > Security:
  - add an authenticator app (QR code and manual key)
  - new recovery codes
  - add, name and remove passkeys
- [ ] Sign-in:
  - "Sign in with a passkey" button
  - a second step after the password when two-step is on
  - a recovery code as the fallback
- [ ] Owner policy: optional, required for owners and admins, or required for everyone. People set it up at their next sign-in. The support user always needs it
- [ ] Recovery:
  - assisted recovery can clear a person's two-step
  - `studiohub reset-2fa <email>` command for a locked-out self-hosted owner
- [ ] History records every security change

**First app to adopt it standalone: Campaign**
- [ ] Optional two-step and passkeys on its local login, using `studioapps.auth`

Done when:
- an owner turns on "required for owners and admins", and an admin is made to set it up at next sign-in;
- a passkey signs in on its own;
- a recovery code works once only;
- `reset-2fa` lets a locked-out owner back in;
- Campaign standalone signs in with a passkey.

---

## Phase F — Ready for the planned apps

### F10: Contact hooks and customer sign-in — hub 0.12.0, studioapps-common 0.4.0

Goal: when Contact, Members and Groups arrive, they slot in. Contact becomes the home of people, and customers get one sign-in.

**studioapps-common**
- [ ] `studioapps.customers`:
  - customer accounts with magic link, password and passkey sign-in
  - sessions and recovery
  - tables kept separate from staff users
  - branded sign-in pages
  - an import format for moving customers into a hub with their password hashes

**StudioHub**
- [ ] Customer store for the account, using the library, at `/_hub/customer/sign-in`, with its own cookie
- [ ] Gateway checks the customer session on manifests' `customer_paths` and passes `X-Studio-Customer*`. Staff and customer sessions never cross
- [ ] Joining: an app's customers are merged by email, keeping passwords. Owners see a summary first
- [ ] Contact hooks:
  - recipes gain their Contact steps when Contact is installed
  - "Bring in existing contacts" runs the `people.list` action in each app and upserts into Contact
  - the shared Person shape (§4.4) is used throughout
- [ ] Catalog paths `/contact`, `/members` and `/groups` added to the reserved names

**Apps**
- [ ] Each app keeps `contact_id` on its customers once known, and still matches by email without Contact
- [ ] `people.list` action in Campaign, Ledger, Forms, Timekeeper and Pages
- [ ] Timekeeper customer bookings move to `studioapps.customers` (first user of the library), standalone and behind the hub

Done when:
- with a test Contact app, "Bring in existing contacts" fills it from all five apps without duplicates by email;
- a Timekeeper customer signs in standalone, the app joins a hub, and the same customer signs in at the hub's customer page with the same password and sees their bookings;
- a staff session doesn't open customer pages as a customer, and a customer session doesn't open staff pages.

---

## Order and overlap

```
F0 ─ F1 ─┬─ F2 ─ F3 ─ F4 ─ F5 ─ F6 ─ F7 ─ F10
         └─ F8 ─ F9   (hub only; can run alongside F2–F7)
```

- **F0, F1, F8 and F9** need nothing from the apps.
- **F2–F7 are where the apps change.** Do each app's part in the same iteration, Campaign first, as it's the reference app.
- **The apps' own usability pass** (design §3.8) can start any time after F0, adopting `@studioapps/ui`.

## Before F0 starts

- [x] Connect `studioappsorg/studio_hub` to this session with push access
- [x] Create `studioappsorg/studioapps-common` (empty, public) and connect it too

# StudioHub build status

## Functional hub (from 5 Dec 2026)

The next phase is in `StudioHub-Functional-Design.md` and `StudioHub-Functional-Iterations.md`
(F0–F10). Progress:

| # | Iteration | Status |
|---|-----------|--------|
| F0 | Shared UI kit and the two-panel shell (hub 0.2.0) | Built; studioapps-common v0.1.0 released |
| F1 | Contract 2 groundwork, History and signed-in devices (hub 0.3.0) | Built; builds on F0 |
| F2 | Shared business settings and email (hub 0.4.0, Campaign, Ledger) | Built; needs studioapps-common 0.2.1 released |
| F3 | Health, logs, backups and server settings (hub 0.5.0, Ledger 0.12.0) | Released; real-server checks to go |
| F4 | Live Home: figures, activity, needs attention (hub 0.6.0, all five apps) | Released; real-server checks to go |
| F5 | Search everywhere (hub 0.7.0, all five apps) | Released; real-server checks to go |
| F6 | Automations engine (hub 0.8.0, all five apps) | Engine, apps and screen released; run history screen to go |
| F7 | Recipes (hub 0.15.0, Ledger 0.21.0, Forms 0.18.0) | Released |
| F8 | Teams (hub 0.16.0) | Released |
| F9 | Two-step sign-in and passkeys (hub 0.17.0, studioapps-common 0.5.0, Campaign 0.18.0) | Released |
| F10 | Contact hooks and customer sign-in (hub 0.18.0–0.19.0, studioapps-common 0.6.0, all five apps) | Released |

### Encrypted at rest (hub 0.22.0, studio-edge 0.2.1, Inbox 0.12.0, 18 Dec)

- **Off-site copies are encrypted** (`sealed.py`): each backup leaves the server as one file,
  `<backup>.tar.gz.age`, encrypted (age, X25519) to the install's backup key (`_hub/backup-keys/`,
  in no backup) and a **recovery key** the owner downloads once from Backups > Off-site copy, then
  confirms kept, after which the hub forgets it. `studiohub open-backup FILE --key KEY --to DIR`
  (or `age -d`) opens one on a new server. Backups on the server stay folders, for instant restores.
- **Every app's data on an encrypted volume**: `bootstrap.sh` runs `studioapps encrypt setup`
  (studio-edge 0.2.1: LUKS2, opened at boot before Docker) on a new server, unless `--no-encrypt`.
  A server with app data already is left alone: its owner runs `studioapps encrypt setup`.
  The edge script now downloads from GitHub when getstudioapps.com doesn't have it yet.

### Files and calendars on computers and phones (hub 0.21.0, Inbox 0.10.0, 18 Dec)

- An app's own host names (mail.<domain> for Inbox) now pass `/dav/*` through as well, so
  Finder, File Explorer and phones' calendar apps reach Inbox's files and calendars (WebDAV,
  CalDAV) behind the hub, as they do on a standalone Inbox.

### Fit to screen (hub 0.20.0, studioapps-common 0.7.0, every app, 18 Dec)

- **Every app fits the screen it's on**, as AstrologyStudio does: the hub and each app scale
  themselves to the window (`startFit()` in the kit), 80% on a small laptop up to 140% on a big
  screen, designed at 1400 × 900. Phones (760px or narrower) keep their own size; printing is 100%.
- **Text size** in Appearance (Fit to screen, 90%, 100%, 115%, 130%), kept per device in the
  `studio_text_size` cookie; every app and open tab follows it at once.
- Window units in styles go through `--ui-vh`/`--ui-vw` (app pixels while scaled), and screen
  measurements through `toCss()` (the kit's splitters and `Pages`, the hub's paging, Ledger's
  lists and designer, Campaign's and Forms' editors, Pages' side pop-up). The bar gives
  `--studiohub-bar` in page pixels (`offsetHeight`).
- Bookings' public booking pages stay at their own size, since websites show them in a frame.

**Tested** in Chrome at 1280×720 (80%), 1920×1080 (120%), 2560×1440 (140%) and 390×844 (phone):
the hub and Ledger fill the window exactly with no page scroll on a computer; lists page to the
room; a Text size chosen in Appearance applies to another open tab at once.

### F10, part 2: Bring in existing contacts (hub 0.19.0, 16 Dec)

- **Bring in existing contacts** (Automations > Recipes, when Contact is installed; the owner runs
  it): the hub asks every other app that declares `people.list` for its people, a page at a time,
  and adds or updates each in Contact with `contact.upsert` (blanks filled in, nothing
  overwritten), matched by email, so someone in three apps is one contact. Apps that declare
  `people.list` are told each person's Contact id with `people.link`; the others keep matching by
  email. It runs in the background (`contact_imports`, migration 021), and an app that fails is
  named while the others carry on. Running it again changes nothing.
- **The contract for apps** (contract 2 actions): `people.list` `{after, limit}` →
  `{people: [Person], next}`; `people.link` `{links: [{email, contact_id}]}` → `{linked}`. Person is
  the shared shape (design §4.4).
- Recipes already took their Contact steps when Contact is installed (F7).

**Tested:** a fake Contact and three apps (one down): one contact per email across apps, a phone
filled in from a second app, paging, ids sent back only to the app that keeps them, the failing
app named, and a second run adding no one.

### F10, part 1: one customer sign-in (hub 0.18.0, studioapps-common 0.6.0, 16 Dec)

- **studioapps-common 0.6.0, `studioapps.customers`:** customer accounts in their own tables
  (`customers`, `customer_sessions`, `customer_links`, `customer_factors`), never staff, each in a
  `realm` ("" when an app runs it standalone; the account's id in the hub). Magic links by email
  (which also make the account, and are how a forgotten password is recovered), passwords (scrypt),
  passkeys, 30-day sessions holding only token hashes, `next` only ever a path on the same site.
  `export_customers()` / `import_customers()` (format `studioapps-customers/1`) carry password
  hashes and passkeys, merging by email; a dry run is the owner's summary. `customers.pages` is the
  branded sign-in page, plain HTML. The plan numbered this common 0.4.0.
- **Hub:** the account's customer store (migration 020) and its sign-in at
  `/_hub/customer/sign-in`, branded from Business > Branding (business name, accent colour, logo),
  with its own cookie (`studio_customer`). Leave the password blank to get a link by email.
  `/_hub/customer/link/{token}`, `/_hub/customer/sign-out`, and `GET /_hub/customer/me` (who, and
  their security token). Attempts are throttled like staff sign-in, and links count against the
  address so nobody can flood inboxes.
- **Gateway:** on an app's `customer_paths` every request goes through, with
  `X-Studio-Customer`, `-Customer-Email`, `-Customer-Name` and `-Customer-Csrf` when a customer of
  *this* account is signed in, and empty when not, so apps can show public pages to anyone (Groups'
  public groups) and send others to the sign-in page. A signed-in customer's changes need their
  token, as staff changes need theirs. Staff and customer sessions never cross: a customer cookie
  opens no staff page, and a staff session makes nobody a customer. These headers are in
  `gateway.HEADERS`, so the Caddyfile copies them.
- **Joining:** `POST /_hub/customers/import/{slug}` (owner; `?dry_run=true` for the summary first)
  takes an app's own customers from its `GET /_studio/accounts/{a}/customers/export`, merging by
  email and keeping passwords and passkeys.
- **Reserved names:** contact, members, groups, bookings, pages, campaign, customer(s).
- New dependency: `python-multipart`, for the sign-in form.

**Tested:** 5 new server tests (`test_f10.py`): a link signs a customer in and the gateway says
who they are (and only then); their changes need their token; a customer session opens no staff
page and a staff session makes no customer; passwords, the wrong one, and an off-site `next`
refused; an app's customers joining with their passwords. Plus the library's own tests.

**F10 in the apps (16 Dec):**
- **`people.list`** in Campaign 0.19.0 (its contacts), Ledger 0.22.0 (every set of books' contacts,
  merged by email), Forms 0.19.0 (everyone who answered with an email), Bookings 0.29.0 (the
  team's customers) and Pages 0.35.0 (everyone who sent a message on any site; Pages' first
  contract 2 action). **`people.link`** in Campaign, Ledger and Bookings, which keep the Contact id
  (`hub_contact_id`); Forms and Pages keep no people, so they match by email.
- **Bookings 0.29.0 moves to `studioapps.customers`:** customers sign in at `/my/` to see their
  bookings, each linking to its private page to move or cancel. Standalone, Bookings runs the
  library in its own file beside the account's database (`customer-sign-in.db`, so it never meets
  the team's `customers` table): link or password. Behind StudioHub, `/my/` is a `customer_path`,
  the gateway says who the customer is, and anyone else goes to the hub's customer sign-in.
  `GET /_studio/accounts/{a}/customers/export` hands its customers to the hub with their passwords.
  Tested: a customer signs in standalone by link, chooses a password, signs in with it and sees
  their bookings; exported and taken into a hub realm, the same password works there; behind the
  hub, /my/ shows the gateway's customer and sends others to the hub's sign-in.
- Ledger's layouts test now reads PDF streams that end with extra bytes (newer fpdf2 output).

**Not checked yet:** the "Done when" end to end on a real server (a Bookings customer signing in
standalone, Bookings joining a hub, and the same customer signing in at the hub). Each part is
tested on its own.

### F9: two-step sign-in and passkeys (hub 0.17.0, studioapps-common 0.5.0, 16 Dec)

- **studioapps-common 0.5.0, `studioapps.auth`:** authenticator codes (RFC 6238, checked against
  the RFC's own test values; a code can't be used twice), 10 recovery codes kept hashed, and
  WebAuthn passkeys through the `webauthn` package. The `auth` extra brings segno (QR codes) and
  webauthn. The UI kit gains `createPasskey()` and `usePasskey()`; the hub keeps a copy
  (`web/src/passkeys.ts`) until it moves from kit 0.1.0.
  The plan numbered this common 0.3.0; the library had moved on to 0.4.1.
- **Tables** (migration 019): `mfa_factors` (an authenticator app, one per person, and named
  passkeys), `recovery_codes`, `login_steps` (a sign-in half done, 10 minutes, 5 tries) and
  `accounts.mfa_policy`.
- **Signing in:** the right password no longer starts a session for someone with a second step: it
  answers `{"two_step": {token, methods}}`, finished with `POST /_hub/login/code` (authenticator or
  recovery code) or a passkey (`/_hub/login/passkey/options`, `/_hub/login/passkey`). **A passkey
  also signs in on its own** (no email or password): it counts as both steps. Someone the policy
  requires to have two-step who hasn't gets `{"set_up_two_step": {token}}` and sets up an
  authenticator app or a passkey before there is any session, so nothing else (the gateway, the
  apps) needed to change. Recovery codes are shown once, when the first method is added.
- **Your account > Security:** add or remove an authenticator app (QR code and the key in groups of
  four), add, rename and remove passkeys, and make new recovery codes. The last method can't be
  removed while the policy requires one.
- **Owner policy:** optional, required for the owner and admins, or required for everyone (on the
  owner's Security tab). Studio Apps support always needs it.
- **Recovery:** an admin approving assisted recovery also clears the person's two-step;
  `studiohub reset-2fa <email> [--account]` does it on the server for a locked-out owner.
- **History:** every security change (methods added and removed, new codes, the policy, resets)
  and sign-ins by code, recovery code or passkey.

**Tested:** 11 new server tests (`test_f9.py`) with a fake passkey device making real WebAuthn
answers (P-256, "none" attestation), including the "Done when" checks for the hub: required for
admins makes an admin set it up at the next sign-in; a passkey signs in on its own (a replay and a
passkey for another site are refused); a recovery code works once only; `reset-2fa` lets a
locked-out owner back in. Plus five wrong codes ending the attempt, assisted recovery, support
always needing it, and History. The common library has its own tests (`test_auth.py`).

### F8: teams (hub 0.16.0, 16 Dec)

- **Tables** `teams`, `team_members`, `team_grants` (migration 018). `grants` stays what the gateway
  and every app read, so nothing else changed: each row is now the person's *effective* role,
  with `direct_role` keeping the role given to them directly (NULL when only a team gives it).
- **Effective role:** the highest of the direct role and every team's role, by the order the app's
  manifest lists its roles (first is highest). `apps.recompute()` works it out whenever a direct
  role, a team's people or a team's apps change, and changes are pushed to the apps as user jobs,
  like any access change, so they apply within seconds. Taking a direct role away leaves a team's;
  leaving a team leaves the direct role and other teams'.
- **API** (owners and admins): `GET/POST /_hub/teams`, `GET/PUT/DELETE /_hub/teams/{id}`,
  `PUT /_hub/teams/{id}/people`, `PUT/DELETE /_hub/teams/{id}/apps/{slug}`. Only the owner can put
  the owner or another admin in or out of a team. Team names are unique in an account.
- **People > Teams:** each team's people and apps; a box to make or change one (name, apps with a
  role each, people), and to delete it. A person's page lists their teams and where each role comes
  from ("Ledger: Bookkeeper, from team Accounts").
- **Invites** can put the new person in teams (`teams` on `POST /_hub/users`).
- **History** records team changes under Access; **search** finds teams and the Teams screen.
- **Account exports** carry teams, and people's direct roles rather than effective ones, so an
  import brings both back.
- **Roles an app drops** in a new version fall back to its default role in teams too.

**Tested:** 8 new server tests (`test_f8.py`), including the three "Done when" checks (a team's
apps given and pushed at once; removing someone keeps what they have directly or from another
team; two teams give the higher role), plus teams round-tripping through an export and import.

### F7: recipes (hub 0.15.0, 16 Dec)

The plan numbered F7 hub 0.9.0; the hub had moved on to 0.14.0, so F7 is 0.15.0.

- **Seven recipes** in `recipes.py`: Website sale, New booking, Booking paid, Form answer to
  contact, Unsubscribe everywhere, New member, Course completed. Each is offered only when its
  apps are installed *and* declare the events and actions it uses, so an older app is never handed
  a step it can't take; otherwise the screen says what's missing ("Needs Campaign", "Ledger needs
  updating"). Contact steps are left out without Contact, and people are matched by email.
  A receipt goes through Campaign's `notification.send` when Campaign is there, and Ledger's own
  `invoice.send` when it isn't.
- **Questions first** where a recipe needs them (Form answer to contact: which form, which list).
  Recipes with questions can be switched on more than once (one per form); others once.
- **Preview** (`POST /_hub/automations/recipes/{id}/preview`): the automation it would make, the
  dry run with the trigger's example, and any of the apps' own links that already do the job.
  Nothing is called or sent.
- **Switching on** (`POST /_hub/automations/recipes/{id}`) saves an ordinary automation through the
  same checks, marked with `recipe`, which can be changed like any other.
- **Apps' own links** (design §6.8): an app with `links: true` in its manifest answers
  `GET /_studio/accounts/{a}/links` and `POST …/links/{id}` (`on`, `covered_by`). When a recipe is
  switched on the hub tells each matching link that an automation does its job, and switches it
  off if the owner ticked it (ticked by default). An app that can't be reached keeps its link, and
  the owner is told.
- **Website sale and Booking paid** split on `source.app` in Ledger's `invoice.paid`, so one
  invoice never gets two receipts. Ledger has to send `source` for this (next).
- **Setup checklist:** "Connect your apps" once two apps are installed, done when there's an
  automation.
- **Screen:** Automations > Recipes (`/automations/recipes`), also offered on the empty list.

**Different from the plan**
- **Website sale doesn't subscribe the buyer to a list.** Ledger's `invoice.paid` doesn't say
  whether the buyer opted in, and adding buyers without consent isn't allowed. It sends the
  receipt and adds the buyer to Contact. A subscribe step can come back once a sale carries the
  buyer's opt-in.
- **New booking doesn't create a Ledger invoice.** `booking.created` carries no price. It adds the
  customer to Contact with a note.
- **New member doesn't add to a Groups group or enrol in a Campaign series:** neither exists yet.
- **Form answer to contact** runs only for answers with the consent box ticked (conditions apply to
  the whole automation), matching what Forms' own link does.
- **Asks are typed ids** (frm_…, lst_…) for now. Choosing from a list needs the apps to offer
  their forms and lists to the hub.

**Tested:** 11 new server tests (`test_f7.py`), including both "Done when" checks that apply:
one receipt when `invoice.paid` arrives twice, and Forms' link switched off once the owner agrees
(and left on, but told, when they don't). Ruff, mypy, the web app's types, tests and build are clean.

### StudioHub 0.9.11: the Studio Apps logo in colour (10 Dec)

- **The bar's mark is the Studio Apps logo:** nine blue squares, the top-right one orange, in its own
  colours whatever accent is picked (a lighter blue on dark).

### StudioHub 0.9.10: Inbox from the catalog (10 Dec)

What Inbox (`studioappsorg/inbox`, docs/StudioHub-changes.md there) needs from the hub, so it
can be installed like the other apps:

- **Server ports from the catalog.** An entry's `publish` lists `[server port, container port]`
  pairs, passed to Docker's port bindings. Only the mail ports (25, 465, 587, 993) may be
  published, each to a container port above 1024, and only one app may hold each: a second app
  wanting a port that's taken is refused before anything is downloaded.
- **Updates of such an app stop the old container first** (the two can't hold the same ports),
  then start the new one; if it isn't healthy the old one is started again. A few seconds
  without mail; senders retry.
- **Names of its own.** An entry's `hosts` (`mail`, `autoconfig`, `autodiscover`) adds a site
  block for those names under the hub's mail domain (`studio.acme.com` → `mail.acme.com`, as
  Inbox works it out), sent straight to the app for Let's Encrypt's checks and mail apps'
  set-up paths only (anything else is a 404), with any X-Studio-* header dropped. Left out
  while the hub has no name (an IP or a port). A hosted hub routes only `mail.<domain>`: one
  mail server for every account.
- **Inbox gets the sending password** (`SENDING_SECRET_APPS`), as its mail server relays through
  the account's provider; the bulk figures still go to Campaign alone.
- **`min_hub`** in a catalog entry: hubs older than it leave the entry out. (Hubs before 0.9.10
  don't know it, so don't upload a catalog with Inbox until hubs are on 0.9.10.)
- Inbox's icon: an in-tray.

### StudioHub 0.9.9: app icons in the bar (10 Dec)

- **The bar's menu shows each app's icon**, the same as on StudioHub's screens, and starts with
  **StudioHub** under the Studio Apps mark (nine squares) instead of "All apps". The switcher shows
  the mark too.
- **Your apps is gone from the left panel:** they're on Home, and in the bar's menu everywhere.

### StudioHub 0.9.8: no lost settings (10 Dec)

- **Two quick changes to Business settings both reach the apps.** A change made while the hub was
  still sending the previous one to an app was folded into it and lost (seen as Members' live test
  failing now and then: the time zone never arrived). A job being sent now takes no more changes;
  a new one is queued.

### StudioHub 0.9.7: buttons where you put them (10 Dec)

- **Buttons on the right, or the left, in every popup and record**, as chosen in Appearance: the
  main button at the far end, with Cancel beside it. Before, a popup's main button stayed on the
  left and Cancel at the far right whatever was chosen.

### StudioHub 0.9.6: the bar everywhere (9 Dec)

- **The bar is on the hub's own screens too**, once someone's signed in. Search, the account and
  Sign out moved into it from the hub's toolbar.
- **Appearance and Your account open in a box** over whatever's on screen: the hub's own page in a
  frame. Only `/me` and what's under it may be framed, and only by pages at the same address.
- **Nothing flashes between apps.** The bar's styles come inside `bar.js`, and an app is shown when
  it has finished drawing (1.2 seconds at most).
- **Every popup in every app** has a thin edge and soft shadow in the person's highlight colour.

### StudioHub 0.9.5: walls between apps (8 Dec)

Every app's container mounts the whole data folder, and until now they all ran as one user, so a
fault in any of them opened the data of all. Each now has a user of its own (`walls.py`).

- **Servers already running** change over by themselves, an app at a time, two minutes after the
  hub is updated: stopped, its files given to its new user, started again. One that doesn't come
  back healthy is put back as it was, and tried again with its next update.
- **Going back to an older StudioHub** leaves running apps alone, but it starts new ones as the
  old user, which can't open the files. Don't update apps from one; come back to 0.9.5 first.
- **Tested** on real Docker with every app in the catalog, updated from 0.9.4: `install/walls-test.py`,
  on every pull request.

### StudioHub 0.9.4: How to (8 Dec)

- The right panel is How to: up to three numbered steps for the screen that's open
  (`web/src/howto.tsx`), then what's good to know. The same in every app.

### StudioHub 0.9.3: bulk email (8 Dec)

- Settings > Bulk email: Campaign's mail-outs can come from their own address, go through their own
  mail server (Postmark's broadcast stream, say), or both. It's sent to Campaign as `bulk`, beside
  `settings`, and to no other app. Campaign uses it from 0.14.2; earlier ones ignore it.

### StudioHub 0.9.2: icons in the bar (8 Dec)

- In the bar at the top of each app, Appearance, the account and Sign out are icons. Pointing at
  one says what it is; the account's says who is signed in. Appearance is there on phones too.

### StudioHub 0.9.1: polish (8 Dec)

- App icons (`web/src/icons.tsx`), in the buttons' colour, on Home, in the left panel, Apps, People and
  automations. Pointing at one in an automation says what happens there.
- Adding someone, and making or changing an automation, happen in a box over the list. An
  automation goes a part at a time: when, each step, finish.
- Long lists come a window's worth at a time, with back, next and jump to a page
  (`web/src/paging.tsx`). `/_hub/history` and `/_hub/account/sending/log` take `offset` and give `total`.
- "Used by" sits at the other end from Save, whichever side the person has their buttons.

### StudioHub 0.9.0: simpler (8 Dec)

- **No menus within menus.** The toolbar is Home, People, Apps, Automations, Business, Settings; each
  section's parts are tabs. Settings replaces Server and takes in Backups and History. The name
  menu is Your account and Sign out. Old addresses still work.
- **An app, not a web site.** On a computer the window never scrolls: only long lists do, inside
  their tab. Every panel in the middle is the same width.
- **Email in one place:** Settings > Email. On a self-hosted hub saving it sets the server's mail and
  every app's (Campaign's included), and clears any app's choice to send its own way. A hub with two
  set up before keeps both until the owner saves there; the screen says so. Apps' own email
  settings are no longer offered under Business > From your apps.
- **People's names and emails** are set by the owner when adding someone, and on their page. The old
  address is told; an invite not yet accepted goes again. Owners change their own email with their
  password; everyone else asks the owner.

### Appearance (hub 0.8.2)

Everyone can choose their own look for StudioHub and every app, at **name menu → Appearance**
(`/me/appearance`; also linked from the bar in every app):
- light, dark or match my device; three light backgrounds and three dark;
- one accent colour: twelve, their own, or each app's own colour (the default);
- buttons under forms and sections on the left or right.

Choices are kept per person (`looks` table, `/_hub/me/look`). `static/look.js` works the colours out
in the browser and sets the `--ui-*` tokens; apps get it inside `/_hub/bar.js`, so they need no
release. Anyone who hasn't chosen sees no change.

Tested: pytest; `npm test` in `web/` (text contrast of 4.5:1 for 76 accents on all six backgrounds);
the hub's screens in Chrome; and the colours and button rows against all seven apps' stylesheets.
Not yet tried in running apps behind the gateway.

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

### F2: shared business settings and email (hub 0.4.0, Campaign 0.11.0, Ledger 0.11.0)

**studioapps-common**
- 0.2.0 ([#4](https://github.com/studioappsorg/studioapps-common/pull/4)): `studioapps.settings`
  (sections, validation, country defaults, `SettingsStore`) and `studioapps.mail` (`Message`, SMTP
  and hub senders, `MailQueue`).
- 0.2.1 ([#5](https://github.com/studioappsorg/studioapps-common/pull/5)): attachments on
  `Message`, so Ledger's invoices go through the hub with their PDF; `settings` and `mail` marked
  typed. **Release it before merging the three below**: they install it from its tag.

**StudioHub 0.4.0**
- Migration 009: `account_settings`, `accounts.settings_version`, `settings_admin_areas`,
  `settings_offers`, `account_apps.own_sending` and `mail_log`.
- **Business** in the toolbar (owners and admins):
  - **Details:** business details, logo and colours (uploads for the logo, the dark-background
    logo and the icon, with previews of a sample invoice and email), country, time and money
    ("Fill in the usual" for AU, NZ, US, GB, CA), tax, your website, and *What admins can
    change* (owner only; sending and tax owner-only to start with).
  - **Sending email:** SMTP, the Studio Apps relay (when `STUDIOHUB_RELAY_HOST` is set) or a
    provider; Send a test; each app through the hub or its own setup; the sent email list with
    Send again and clearing failures from Needs attention.
  - **Role names:** the hub's and each app's roles, Owner fixed, Reset to default.
  - **From your apps:** the side-by-side choice when an app joins.
- Logos are served publicly at `/_hub/brand/{account}/<kind>-<hash>.<ext>`, cached for a year
  and sandboxed; SVGs with scripts are refused.
- **Push and pull:** a change bumps `settings_version` and queues a `settings` job for every app
  that declared the section; apps pull with `GET /_hub/api/apps/{app}/accounts/{a}/settings?version=`.
  Only Campaign gets the sending section's secrets. An app's role names go only to that app.
- **Joining (§5.4):** turning on an app that uses shared settings, or updating one to a version
  that does, first asks it for its own values (`settings_offer` job), and only then sends the
  hub's. Differences are offered; nothing changes until someone allowed to confirms.
- **App email:** `POST /_hub/api/apps/{app}/accounts/{a}/mail` (attachments allowed) is queued
  and sent by the job runner through Campaign's Notifications (`notifications.send` action, with
  an Idempotency-Key), else the account's sending, else the server's mail. Retried for about a
  day; failures show in Needs attention; the log is kept 90 days.
- Needs attention: "{app} has business details to share" and "N emails weren't sent". The
  setup checklist starts with business details and sending email.
- Account exports carry the business settings.

**Campaign 0.11.0** ([campaign 0.11.0-Dev](https://github.com/studioappsorg/campaign/tree/0.11.0-Dev))
- Contract 2: `uses_settings: [profile, branding, regional, sending, roles]`, the
  `notifications.send` action.
- The hub's sections are stored "from StudioHub" and copied into Campaign's own groups
  (business, sender, brand logo and accent, test-email server). Business and Sender show
  *Set in StudioHub · Change in StudioHub* and the API refuses changes to them there.
- Bulk sending starts out with the hub's SMTP (or Postmark/SMTP2GO key) when no service was
  chosen in Campaign; one chosen there stays.
- Notifications: other apps' email, wrapped in the account's brand, queued and retried.
- Settings shows greyed out to non-owners, with who to ask.

**Ledger 0.11.0** ([ledger 0.11.0-Dev](https://github.com/studioappsorg/ledger/tree/0.11.0-Dev))
- Contract 2: `uses_settings: [profile, branding, regional, tax, sending, roles]`.
- The hub's sections are kept per account (`<account folder>/shared.db`). **New books** start
  with the hub's name, email, phone, address, tax number, registration and year end; existing
  books keep their own, and Settings says so.
- Quotes, invoices, statements and repeating invoices go through the hub with their PDF,
  queued and retried every minute if the hub can't be reached; never silently another way.
- The whole Settings screen is owner-only (greyed out for others), and people who don't own the
  books can't change the organisation or tax rates through the API either.

**How it was tested**
- StudioHub: 166 server tests pass, 6 skipped without Caddy (19 new in `test_f2.py`); ruff, ruff format and mypy (strict)
  clean; web typecheck and build clean. The Business screens were checked in Chromium at 1500 px
  in light and dark.
- Campaign: 270 tests pass (7 new); Ledger: 191 (7 new); both ruff and mypy clean, web builds clean.
- **End to end** on this machine: the real hub, Campaign and Ledger as separate processes in hub
  mode, with a local SMTP server:
  - changing the business name in the hub showed in Campaign about a second later, locked, and
    Campaign refused a change to it; a new Ledger set of books started with the hub's details;
  - Ledger stopped, the name changed in the hub, Ledger started: it had the new name at once
    (its start-up pull), with the hub's push still retrying;
  - a Ledger invoice arrived through Campaign's Notifications, branded, with the PDF; with
    Campaign removed from the account it arrived plain, through the account's sending, with the PDF;
  - a bookkeeper's change to Ledger's organisation and a Campaign user's change to settings
    were refused;
  - turning Ledger on again for the account offered its different business name and address
    side by side, and its regional and tax details for the empty sections.
- **Not tested here:** the gateway in front (requests went to the apps with the gateway's
  headers directly), real Docker images, and the Cloudflare DNS step (below).

**Left for later**
- **Hosted DNS records for the sending domain** (SPF, DKIM, return path, set through the
  Cloudflare API): this depends on the SES relay (`mailstudio.email`), which isn't set up yet.
  The Sending screen offers the relay only when `STUDIOHUB_RELAY_HOST` is set.
- The hub's own invites and resets still use the server's mail, not the account's sending.
- Campaign has no notification templates yet: a message's `template` is accepted and ignored,
  and its text is wrapped in the brand.
- Campaign and Ledger don't use `@studioapps/ui` yet, so their gates and locks are small local
  versions of `SettingsGate` and `LockedField`, styled the same.
- Role names reach the apps, but the apps don't show them yet.

### F6: automations (release 1 of 4 built 6 Dec: the hub's engine)

On the `0.8.0-Dev` branch of studio_hub, with `plan-sales-from-ledger` merged in (sales come from
Ledger's `invoice.paid`; Pages has no actions and reports `message.received`). The apps' side
(release 2), the Automations screen (3) and run history (4) are still to come.

**StudioHub 0.8.0: the engine** (`automations.py`, `placeholders.py`, `schemacheck.py`,
`webhooks.py`, `api/automations.py`, migration 013)
- **Tables:** `automations`, `automation_steps`, `automation_runs`, `automation_run_steps`, and
  `automation_notices` for the `notify` action. `accounts.automations_paused` pauses them all.
- **Matching:** when an app's event arrives, each switched-on automation for that app and event
  whose conditions all hold (equals, not equals, contains, doesn't contain, is empty, isn't empty,
  greater than, less than; text compared ignoring case) gets a run, in the same transaction as the
  event. An event the hub already has (same app `id`) starts nothing new. A fault in matching is
  logged and undone on its own, so it never stops events arriving.
- **Steps run one at a time** from the job runner, with the jobs' back-off (10 s up to 6 h, nine
  tries in all, about 10½ hours). Each call to an app is
  `POST /_studio/accounts/{a}/actions/{action}`, signed, with `Idempotency-Key: <run>:<step>` and
  the claims `run` (the run's id) and `automation` (its name, for "by automation: {name}").
  A refusal (400, 404, 422…) stops the run at once; being unreachable, 401/403/408/409/429 and
  5xx are retried.
- **Placeholders:** `{{event.…}}` (the event's data first, then `id`, `type`, `app`,
  `occurred_at`, `actor`, `link`) and `{{steps.<name>.…}}`, lists by position (`items.0.name`),
  with `default: "…"`, `lower` and `date` / `date: "%d %b %Y"`. A value that is exactly one
  placeholder keeps its type; a placeholder with nothing behind it leaves the field out.
- **Checked when saved,** with every problem listed in words: the trigger is an event the app
  declares; each step is a declared action; inputs fit the action's JSON Schema (placeholders
  pass the type checks until run time); `{{event.x}}` exists in the event's example;
  `{{steps.x.y}}` is an earlier step and something it returns; filters are known.
- **Built-in actions:** `email.send` (queued in the hub's mail, so through Campaign's Notifications
  when installed); `webhook.post` (public addresses only, checked after the name is looked up and
  connected to that address so it can't be swapped; HTTPS only on hosted; signed
  `X-Studio-Signature: sha256=HMAC(secret, "<timestamp>.<body>")`, the secret shown once when
  saved and kept when the automation is changed; sends the event if no body is given);
  `wait` (up to 30 days); `notify` (Needs attention for owners, admins or chosen people, gone
  once dismissed).
- **Guards:** an event caused by a run of the same automation doesn't start it again; a chain of
  automations stops at depth 3 (A→B→A runs, the next B is stopped and shown); 500 runs start an
  hour per account, the rest queue with a Needs attention item; pause one automation or all.
  A paused automation ignores new events, and its runs wait at their next step.
- **Permissions:** saving needs owner or admin, access to the trigger's app, and a role in each
  step's app that the action allows (`roles` on the action in the manifest; none listed means any
  role). Checked again before every step: if the author has lost the role, the run stops with
  "The person who saved this automation no longer has a role that allows this step."
- **Runs:** each step's input (filled in), output and error are kept, 90 days. Failed runs, and
  runs the loop guard stopped, show in Needs attention. Retry from a step (the stopped one or an
  earlier one: steps keep their idempotency keys) or skip the stopped one. Someone who can't open
  every app a run touched sees its status but not its data.
- **API** (owners and admins): `GET /_hub/automations/catalog` (every event with its example and
  every action with its schema, the hub's own included, each marked `allowed` for this person);
  `GET/POST /_hub/automations`, `GET/PUT/DELETE /_hub/automations/{id}`, `…/{id}/pause`,
  `…/{id}/resume`; `GET/PUT /_hub/automations/settings` (`paused`); `GET /_hub/automations/runs`
  (`status`, `automation`, `before`), `GET …/runs/{id}`, `POST …/runs/{id}/steps/{n}/retry`,
  `…/skip`, `POST …/runs/{id}/dismiss`. Changes are recorded in History under a new kind,
  Automations.

**For the apps (release 2):** take `POST /_studio/accounts/{a}/actions/{action}`, keep the
reply of a *successful* call under its `Idempotency-Key` for 7 days and hand it back for a repeat,
and send `caused_by` set to the `run` claim on any event the action leads to. Declare `roles` on
actions that need more than any role.

**How it was tested**
- StudioHub: 209 server tests pass, 6 skipped without Caddy (20 new in `test_f6.py`, including
  each "Done when": Form answer → subscribe in Campaign end to end; Campaign down and then its
  reply lost, retried with the same key, one subscriber; a refused step in Needs attention and
  retried once fixed; A→B loop stopped at depth 3; an admin without Ledger refused a Ledger
  step). Ruff and mypy clean; the web app type-checks and builds.

**Still to do in F6**
1. ~~Release 2, the apps~~: released 6 Dec (Forms 0.14, Campaign 0.14, Ledger 0.15, Timekeeper
   0.14, Pages 0.27; hub 0.8.0), with fixes since: Forms 0.14.2, Campaign 0.14.1, Ledger 0.15.1,
   Timekeeper 0.14.1, Pages 0.27.1.
2. ~~Release 3, the Automations screen~~: hub 0.8.1 (below). Release 4, run history (the API is
   here; until then the "failed runs" link in Needs attention opens the Automations list).
3. The "Done when" checks on a real server.

**StudioHub 0.8.1: the Automations screen (release 3, 6 Dec)** (`web/src/pages/Automations.tsx`,
`AutomationEditor.tsx`, `automation.tsx`)
- **Automations** in the toolbar (owners and admins). Each automation is drawn as its apps' icons
  joined by arrows (a letter on a tile for apps without an icon; a clock for a wait), with a
  sentence beside it: "When a response is received in Forms, if consent is yes: add to a list in
  Campaign, then tell people in Needs attention." Pause or switch on each one, or all of them.
- **The editor** is a form for the trigger (event, then conditions) and one per step. Each step's
  boxes come from its action's JSON Schema: text, numbers, yes/no, choices, lists, and JSON for
  anything nested; `notify` gets tick boxes for the owner, admins and each person. **Insert a
  value** puts `{{event.…}}` or an earlier step's `{{steps.<name>.…}}` into a box. Events and
  actions your roles don't allow are listed but can't be picked. Steps move up and down. Every
  problem the server finds is listed in words. A webhook's secret shows once, with Copy.
- **Test with a sample:** `POST /_hub/automations/try` takes the automation as it stands (saved or
  not) and the trigger event's example from the app's manifest, and shows whether each condition
  holds and each step's input filled in. Earlier steps' results stand in as
  `[subscriber_id from subscribe]`. Nothing is called, sent or saved.
- **Fixes found while building it:** a condition on a tick box now takes yes or no (it only matched
  true before), for real runs too; a webhook written as a private or local IP address
  (`10.0.0.1`, `127.0.0.1`, `[::1]`, `localhost`) is refused when saved, not only when it runs.
- **Tested:** 216 server tests pass, 6 skipped without Caddy (4 new); ruff, mypy, tsc and the
  build are clean. Checked in a browser against a local hub with three apps: made, tried, saved,
  paused and listed automations; a private webhook address refused; the secret shown once.

**Email behind the hub (6 Dec).** Every app now hands its email to the hub (§5.3): Forms 0.14.2,
Timekeeper 0.14.1 and Pages 0.27.1 joined Ledger. Campaign is the exception: the hub hands mail
to Campaign's Notifications.

**Email in one place** (decided 6 Dec): done in 0.9.0, below.

### F5: search everywhere (released 6 Dec; checks on a real server to go)

On the `0.7.0-Dev` branch of studio_hub, and in the apps: Ledger `0.14.0-Dev`, Campaign
`0.13.0-Dev`, Forms `0.13.0-Dev`, Timekeeper `0.13.0-Dev`, Pages `0.25.0-Dev`.

**StudioHub 0.7.0**
- `GET /_hub/me/search?q=` (`search.py`): asks every app the person can open, in parallel, signed
  with their hub ID and app role, and waits 800 ms; an app later than that is named in `slow` and
  never holds up the rest. Results grouped by app, links kept inside each app. The hub adds its
  own: "Open <app>", its screens (by role; Server screens on a self-hosted hub only), and people
  for owners and admins.
- **The box** is `/_hub/search.js` and `search.css`, used by the hub's own screens and by the bar
  inside every app. **Changed from the plan:** it isn't in `@studioapps/ui`; the hub serves it,
  so it's the same box everywhere without a kit release (the hub's web app is still on kit 0.1.0).
- Keys, as agreed on 6 Dec: Ctrl/Cmd + K anywhere except in a rich-text editor (which keeps it for
  "insert link"; `data-own-shortcuts` opts any other element out); "/" when the cursor isn't in a
  field. Arrows move, Enter opens (Ctrl/Cmd + Enter in a new tab), Esc closes. A visible Search
  button in the hub's toolbar and in the bar shows the shortcut. Recent searches are kept in the
  browser only. Inside an app, its own results come first.

**The apps** (each `GET /_studio/accounts/{a}/search?q=&user=&limit=`, filtered as its own
screens are, and the manifest's `search: true`)

| App | Finds | Who sees what |
|---|---|---|
| Ledger 0.14.0 | Invoices, bills, quotes and credits by number (INV-0042, inv42, 42), reference or contact; contacts; items | Only books the person belongs to; links open those books. Also `GET /api/search` for Ledger itself |
| Campaign 0.13.0 | Campaigns, lists, subscribers (with the contacts screen's own match) | Everyone with Campaign |
| Forms 0.13.0 | Forms, and answers by every word typed (the answers screen's own match); not spam | Owners and members alike |
| Timekeeper 0.13.0 | Bookings (nearest in time first), services, customers (the screens' own matches) | Owners everyone's; team members their own |
| Pages 0.25.0 | Pages by title or address, posts by title | Owners every site; managers and editors pages and posts; authors posts only |

Pages has no orders yet, so they're left out (as on Home).

**How it was tested**
- StudioHub: 189 server tests pass, 6 skipped without Caddy (4 new in `test_f5.py`: a customer's
  name found in three apps at once; a Forms member never seeing (or asking) Ledger or Campaign,
  nor people or admin screens; an app slowed to 2 s left out and named, the search back in under
  1.5 s; the box served for the bar). Ruff and mypy clean, web builds.
- Ledger 201, Campaign 275, Forms 139 (5 skipped), Timekeeper 114 (6 skipped), Pages 315: all
  pass, each with a new search test by role.
- In Chromium against a running hub with three stand-in apps: Ctrl+K and typing on Home; inside
  an app page with the bar, "/" opening the box, Ctrl+K from a plain field, an editor keeping
  Ctrl+K, and Enter opening the result.

**Still to do in F5**
1. Released and in `catalog/catalog.json`: StudioHub 0.7.0, Ledger 0.14.0, Campaign 0.13.0,
   Forms 0.13.0, Timekeeper 0.13.0, Pages 0.25.0. Upload it to getstudioapps.com/catalog.json.
2. The "Done when" checks on the test server: a customer's name finding their invoice, booking and
   form answer in one list; Ctrl/Cmd + K inside Campaign behind the hub.

### F4: live Home (released 6 Dec; checks on a real server to go)

On the `0.6.0-Dev` branch of studio_hub, and in the apps: Ledger `0.13.0-Dev`, Campaign
`0.12.0-Dev`, Forms `0.12.0-Dev`, Timekeeper `0.12.0-Dev`, Pages `0.24.0-Dev`.

**StudioHub 0.6.0**
- Migration 012: `app_stats`, `app_attention` (the 2-minute cache), `dismissed_attention`,
  `home_tiles`, and `events.link` with an index for the feed.
- `dashboard.py` asks apps in parallel, signed, with a 2.5-second limit; answers that come later
  are kept for next time. Attention calls carry the person's hub ID and app role (`user`,
  `role` claims). A slow or broken app leaves its tile without figures and its items out.
- **Figures:** fetched by the job runner every 10 minutes, and when Home opens if older than 2.
  Each tile shows up to two, from those the person's role allows; **Choose figures** picks them.
  Values come as `{value, text}` (the app formats money) or a bare number.
- **Needs attention:** the apps' items merged with the hub's by level (urgent, normal, info),
  links kept inside each app, on every screen's left panel. × puts one aside for a day; it comes
  back sooner if its count goes up.
- **Activity:** the last 50 feed events in apps the person can open, narrowed by each event's
  `roles`, newest first by when they happened, linked to the record. Kept 90 days.
- `GET /_hub/me/home`, `PUT /_hub/me/home/tiles/{slug}`, `POST /_hub/me/attention/{key}/dismiss`.
  Events may carry `link`.

**The apps** (each contract 2, each tested behind a stand-in hub)

| App | Figures | Needs attention | Activity |
|---|---|---|---|
| Ledger 0.13.0 | Owed to you, cash in this month, overdue invoices, bills due this week | Overdue invoices, inbox, bank lines to match, bills due (owner, bookkeeper); tax return and year end (accountant too) | Invoice paid |
| Campaign 0.12.0 | Emails sent this month, subscribers, campaigns sent | Sending stopped (urgent), complaints, bounces this week, campaigns going out today | Campaign sent |
| Forms 0.12.0 | New answers this week, unread answers, forms | Unread answers, form by form | New answer |
| Timekeeper 0.12.0 | Bookings today, this week, waiting for approval | Waiting for approval: an owner's are everyone's, a team member's their own | Booked, requested, approved, moved, cancelled |
| Pages 0.24.0 | Messages this week, unread messages, pages live, sites | Unread messages, for owners and each site's managers and editors | Site published, message (owners) |

- Each app answers `GET /_studio/accounts/{a}/stats` and `…/attention?user=` from the same
  queries as its own screens (Ledger's from its Needs doing panel), and its own home screen is
  unchanged. Events use the same names as the app's webhooks, with stable ids, sent only once
  the change is saved: Forms and Timekeeper through their own job queues (retried like
  webhooks), Ledger, Campaign and Pages from a background thread.
- Ledger adds up an account's books in the first set's currency; its links open the right books
  (`?books=`). Pages' links open the right site (`?site=`).
- **Changed from the design:** Pages has no orders, visits or comments yet, so its figures and
  attention are its messages and sites instead. Forms, Timekeeper and Pages move from contract 1
  to 2; their old `stats` replies are now under `"stats"`.

**How it was tested**
- StudioHub: 185 server tests pass, 6 skipped without Caddy (5 new in `test_f4.py`: an owner's
  figures, attention and activity; a Ledger Accountant seeing Ledger's figures their role allows
  and no Campaign tile; putting an item aside and its return when the count goes up; a stopped
  app leaving Home working with its tile blank; figures every 10 minutes and activity kept 90
  days). Ruff and mypy clean, web builds.
- Ledger 200 tests, Campaign 274, Forms 138 (5 skipped), Timekeeper 113 (6 skipped),
  Pages 313: all pass, with new tests for each app's figures, attention by role and events.
- Home checked in Chromium against a running hub with two stand-in apps.

**Still to do in F4**
1. Released and in `catalog/catalog.json`: StudioHub 0.6.0, Ledger 0.13.0, Campaign 0.12.0,
   Forms 0.12.0, Timekeeper 0.12.0, Pages 0.24.0. Upload it to getstudioapps.com/catalog.json.
2. The "Done when" checks on the test server: all five apps' figures for an owner, a Forms
   member seeing unread answers, a paid invoice in activity within a minute.

### F3: health, logs, backups and server settings (released 6 Dec; checks on a real server to go)

Released as StudioHub 0.5.0 (`studiohub@sha256:8e30a527…`) and Ledger 0.12.0
(`ledger@sha256:e4751b02…`), both in `catalog/catalog.json`.

**StudioHub 0.5.0**
- Migration 010: `app_health`, `app_uptime`, `server_backups`.
- **Health:** the job runner checks every app each minute (`/_studio/health`, plus the
  container's state, restarts, memory and CPU through Docker's read-only API where the hub
  manages Docker). Three misses: Not responding (Stopped if the container has exited), first
  in Needs attention. 15 minutes down: one email to the owners of accounts using it; back up:
  another. An app being installed or updated shows Updating, never down.
- **Apps screen:** a dot and a word per app with 7-day uptime, refreshed every 30 seconds.
  Details: last check, container, the app's own checks, per-account problems
  (`*_failed` events), and for owners on a self-hosted server its log.
- **Logs:** `GET /_hub/server/apps/{slug}/logs`, the last 500 lines, shown or downloaded.
  Owners on self-hosted only, read-only, recorded in History. Passwords, keys, bearer tokens,
  hub credentials, Stripe and AWS keys and passwords in URLs are masked.
- **Server backups:** `_apps/` and `_hub/` (without the backups themselves) on the same
  schedule as accounts, kept as many, copied off-site with the backup command; Back up the
  server now.
- **Server settings after setup:** mail (a test first, nothing saved unless it arrives) and
  backups (how often, how many, the off-site command, with **Test the copy**). Saved in
  `_hub/settings.env` beside the domain, so the server backups have them. **Changed from the
  design:** not a `server_state` table, because the wizard already keeps the domain and mail
  there and the hub reads it at start; saving restarts the hub. A setting the server's own
  environment sets wins and shows "set on the server"; the domain the wizard chose still wins
  over the environment, as before.

- **Domain change** (Server > Domain, migration 011): the wizard's DNS check, then the hub's
  site answers on both domains while the hub asks `https://<new>/_hub/health`, so nobody is
  sent to an address without a certificate; if it doesn't answer within 90 seconds, the site
  goes back and nothing changes. Then the switch-over: the old domain redirects for 30 days,
  the address is saved, the hub restarts, and each app gets a `reconfigure_app` job that
  recreates its container with the new base URL once the hub runs at it (started beside the
  old one, switched when healthy, as an update is). Undo within 30 days; after that the old
  domain's redirect is dropped. Typed confirmation, and a passkeys warning. **Changed from
  the design:** the redirect is a 302, not a 308, so undoing isn't defeated by browsers
  remembering a permanent redirect; and only the domain just left redirects (A → B → C
  keeps B's redirect, not A's).
- **Updates** (Server > Updates): automatic or notify for StudioHub and each app, and an
  update window in the owner's time zone (any time, or whole hours such as 01:00–05:00, past
  midnight too). Automatic updates are queued by housekeeping inside the window; a version
  whose update failed isn't tried again on its own. The hub's own automatic update keeps to the
  window too. Everything can still be updated by hand on the Apps screen.
- **Off-site copies as a form** (Server > Backups): S3-compatible storage, Backblaze B2, or SFTP
  (a password, kept obscured, or a private key). Kept in `_hub/offsite.json` and written as
  rclone's config in `_hub/offsite.conf` (both 0600, both in the server's backups); a small
  test copy goes first and nothing is saved unless it works. The command stays under
  Advanced, and gains `{name}` so each backup lands in a folder of its own. rclone is now in
  the hub's image.
- **Server overview** (`/server`): domain, email, backups, updates and support access together.
  Support access moves there on a self-hosted server; People keeps it when hosted, where there's
  no Server screen.

**Ledger 0.12.0**
- An account's `books/` folder is the list of its books: books found there that the main
  database doesn't list are listed again, owned by the account's owners, on start-up, when an
  account is first used behind the hub, and on the hub's sync, which a restore asks for.
  Standalone too. **Changed from the design:** the books' folders were already in each account's
  folder, so instead of moving a list file, the folder itself is the list.
- `/_studio/health` reports `checks`: database, disk, sending.

**How it was tested**
- StudioHub: 180 server tests pass, 6 skipped without Caddy (8 in `test_f3.py`, and 6 in
  `test_f3_domain.py`: the move from `studio.acme.test` to `studio.acme2.test` with its
  certificate check, apps recreated only once the hub runs at the new address, the redirect,
  undo and the end of the 30 days; nothing changes without DNS or a certificate; apps updating
  themselves only inside the window and not retrying a failed version; a window past midnight
  in Perth's time; off-site targets with a stand-in rclone, including a refused key, kept
  secrets and an obscured SFTP password). Ruff and mypy clean, web builds.
- Ledger: 195 tests pass (4 new: books restored into the folder are listed again, on start-up,
  standalone, and the health checks).
- The Apps and Backups screens were checked in Chromium against a running hub with Campaign,
  and Server, Updates, Domain and the off-site form against a running hub.

**Still to do in F3**
1. The "Done when" checks on the test server, which need a real one: stop a container and see
   Not responding within 3 minutes and the email at 15; the domain change from
   `studio.acme.test` to `studio.acme2.test` (DNS for both, so Caddy can get certificates); an
   off-site upload to a real bucket; a restored account listing all its Ledger books.
2. Upload `catalog/catalog.json` to `https://getstudioapps.com/catalog.json`; hubs pick it up
   within 6 hours, or at once with "Check for updates" on the Apps screen.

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
- **Account folders belong to the apps' user** (until 0.9.5, which gives each app its own; 10001, `STUDIOHUB_APP_UID`): the hub makes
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

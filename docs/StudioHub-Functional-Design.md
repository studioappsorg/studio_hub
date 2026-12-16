# StudioHub — Functional Hub Design

Studio Apps · Gavin Melhuish · Agreed 5 Dec 2026
Builds on `docs/StudioHub-Design.md` (20 Nov) and hub 0.1.4 on `studioappsorg/studio_hub` main.

---

## 1. Goal

StudioHub already decides who gets in, and it installs, updates and backs up the apps. This phase makes it the place where the business runs. It should:

- **Hold the business's details once.** Name, logo, address, tax number, currency, time zone and email sending are entered in the hub, and every app uses them.
- **Join the apps up.** A sale on the website creates the contact, raises the invoice and sends the receipt without anyone copying data between apps.
- **Show what needs attention.** The home screen shows figures from each app, what has happened recently, what needs doing, and one search box across every app.
- **Be easy to run and trust.** It covers app health and logs, settings that can change after setup, an audit log, sessions, teams, two-factor sign-in and passkeys.
- **Be ready for Contact, Members and Groups** before they're built.

### Standalone first (applies to every section)

Every Studio app must still run on its own, without StudioHub, with nothing missing that it needs to do its job. So:

- **Nothing moves out of the apps.** Settings screens, sending setup, local login, webhooks and each app's own home screen stay in the app. The hub adds a layer on top. It never becomes the only place something can be set.
- **Hub mode only changes where a value comes from.** With `STUDIO_HUB=on` the app takes values from the hub and locks those fields. With `STUDIO_HUB=off` the same fields are editable in the app as they are today.
- **Apps keep their own copy.** Values the hub pushes are written into the app's own settings store, so an app taken out of the hub carries on with the last values it had.
- **Coming into the hub imports, never wipes.** When an app joins a hub, its existing settings are offered to the hub, the same way local logins are imported now (§5.4).
- **Same code, two callers.** Each contract 2 endpoint (actions, stats, attention, search) runs the same code the app's own screens use. The hub is just another caller.
- **Shared code goes in the `studioapps` namespace package** (decided 1 Dec), so that standalone and hub mode use one implementation, not two.

### Built for non-technical people

The people using the hub run small businesses. They aren't technical, so the layout and wording carry as much weight as the features. §3 sets the rules. Every screen in this design follows them.

Each section below ends with a **Standalone** note saying what the app does on its own.

### In scope
0. Usability, layout, who can change settings and role names, in the hub and every app (§3)
1. Contract 2: what an app declares and exposes so the hub can do all of the below (§4)
2. Shared business settings (§5)
3. Cross-app automations (§6)
4. Live home dashboard: figures, activity, attention, search (§7)
5. App health and logs; the backup gap (§8)
6. Server settings that can change after setup: domain, email, backups, updates (§9)
7. Audit log and sessions (§10)
8. Teams, two-factor sign-in and passkeys (§11)
9. Hooks for Contact, Members and Groups, including customer sign-in (§12)

### Not in this phase
- **Hub tabs (iframes).** The 27 Nov tabs design still stands. Nothing here gets in its way, and the search palette (§7.4) is built so the tab bar can reuse it.
- Billing for hosted plans.
- OIDC for apps on other servers.
- A visual flow editor for automations. v1 has forms and recipes (§6.5).

---

## 2. Where we start

| Already there | Gap this design fills |
|---|---|
| Users, invites, roles, per-app grants, recovery | No teams, no 2FA or passkeys, sessions not visible |
| `POST /_hub/api/apps/{app}/events` stores events | Nothing reads them. No routing between apps |
| Contract has `GET …/stats` | Never called. Dashboard is a grid of links |
| `/account/email` sets the hub's own mail server | Apps each ask for their own sending setup and business details |
| Setup wizard sets the domain once | No way to change domain, backup target or update timing later |
| Backups of `/data/<account>/` | `/data/_apps/<app>/` isn't backed up. Ledger's list of books lives there |
| `installs.log` for runner jobs | No view of app health, container state or app logs |

---

## 3. Usability and layout

### 3.1 Who it's for
Owners and staff of small businesses: sole traders, consultants, a front desk. Most have never run a server or set up DNS. **If a screen needs a technical word, it explains it in the same sentence or hides it behind "Advanced".**

### 3.2 Same shell as the apps
StudioHub adopts the layout the apps already use, so moving between the hub and an app feels like one product:

- **The logo is always top left.** One horizontal toolbar reaches every section from every screen, as in Campaign and Ledger.
- **Two side panels** on wide screens, the same component as Ledger's (`panels.tsx` and `splitter.tsx`). They're resizable by dragging, fold away, and remember how you left them.
- **The theme** is linen light and navy dark, as in every app.

```
┌──────────────────────────────────────────────────────────────────────────┐
│ StudioHub  Home  People  Apps  Automations  Business  History  Server  ? │ Gavin ▾
├───────────────┬──────────────────────────────────────────┬───────────────┤
│ Needs         │ Hello, Gavin                [Search ⌘K]   │ About this    │
│ attention     │                                          │               │
│               │ ┌────────┐ ┌────────┐ ┌────────┐          │ Help for the  │
│ ● 3 invoices  │ │Campaign│ │ Ledger │ │ Pages  │          │ screen you're │
│   overdue     │ │ 1,240  │ │ $4,310 │ │ 3 new  │          │ on, or details│
│ ● 5 form      │ │ sent   │ │ owed   │ │ visits │          │ of what you've│
│   answers     │ └────────┘ └────────┘ └────────┘          │ selected      │
│ ● Website     │                                          │               │
│   sale failed │ Recent activity                          │               │
│               │ 10:42 INV-0143 paid by Lee Catering       │               │
│ Today         │ 10:15 New booking: Sam Lee, Mon 9:00      │               │
│ 6 bookings    │                                          │               │
└───────────────┴──────────────────────────────────────────┴───────────────┘
```

- **Left panel: what needs doing.** This is the hub's version of Ledger's "Needs doing" panel: Attention items (§7.3) plus a few figures for today. It's the same on every hub screen, so problems are never out of sight.
- **Right panel: about what's on screen.** On Home and list screens it shows help for that screen. When something is selected, it shows that thing at a glance:
  - a person: their apps, teams, last sign-in and 2FA status
  - an app: health, version, update status
  - an automation run: each step and its result
- **The centre** holds the main content.
- **Narrow screens:** both panels fold into buttons on the toolbar. The left panel's count shows on its button.
- **The panel and splitter components move to a shared web package** (`@studioapps/ui`), with the toolbar, cards, forms, tables and empty states. The hub and every app use the same parts, so they can't drift apart.

### 3.3 Toolbar sections

| Section | What's there | Who sees it |
|---|---|---|
| **Home** | App tiles, activity, search (§7) | Everyone |
| **People** | People, teams, invites, who can open which app | Owner, admins |
| **Apps** | Installed and available apps, health, updates | Owner, admins |
| **Automations** | Recipes, your automations, run history | Owner, admins |
| **Business** | Shared business settings (§5) | Owner; admins if allowed (§3.5) |
| **History** | The audit log (§10.1) | Owner, admins |
| **Server** | Domain, server mail, backups, updates (§9) | Owner, self-hosted only |
| **?** | Help, and "What's new" after an update | Everyone |

Users (the account role) see only Home and Help, with their own name menu (Me, Security, Signed-in devices, Sign out).

### 3.4 Plain words

| In this design | On screen |
|---|---|
| Grant | Access ("Can open Ledger as Bookkeeper") |
| Automation | Automation, with a plain sentence: "When a website sale happens → add the buyer to Contact → create a paid invoice → send a receipt" |
| Audit log | History |
| Sessions | Signed-in devices |
| 2FA / TOTP | Two-step sign-in, with an authenticator app |
| Passkey | Passkey, with "sign in with your fingerprint, face or phone" |
| Health | "Running", "Not responding", "Updating" |

### 3.5 Who can change settings (hub and every app)
Critical settings are things like sending email, tax, branding, domain, backups, security policy and app installs. **Only people allowed to change them can use the settings screens.**

- **One rule everywhere:**
  - **Standalone app:** the app's Owner role.
  - **Hub:** the account Owner, and Admins only if the owner allows it per area (e.g. Business > Tax stays owner-only).
- **Everyone else sees Settings in the toolbar, disabled.** It's greyed out with a note: "Only owners can change settings. Ask Sam Lee (owner)." People know the settings exist and who to ask, but can't open them.
- **Inside a settings screen there are two kinds of lock,** shown differently:
  - *Owner only*: a padlock and "Only owners can change this".
  - *From StudioHub*: the hub's mark and "Change in StudioHub", with a link (§5.2).
- **The server enforces it.** The rule is checked on every settings call, not only by hiding things in the page.
- **Today the apps differ.** Campaign hides Settings from non-owners. Ledger shows Settings to everyone, with some cards owner-only. Both move to the rule above, through a shared `SettingsGate` component in `@studioapps/ui`.
- **Personal preferences aren't critical settings.** Things like theme, panel widths, the person's own name, password, passkeys and notification emails stay available to everyone under their name menu.

### 3.6 Visual rules for non-technical users
- **Show, then explain.** App tiles have icons and figures. Automations are drawn as app icons joined by arrows. Health is a coloured dot with a word.
- **Every empty screen says what to do next,** with one button. For example, no apps yet: "Add your first app" with the catalog below.
- **A setup checklist** stays in the left panel until it's done. Steps: business details, sending email, first app, invite your team, backups. Each step opens the screen that does it.
- **One main action per screen,** placed in the same spot every time. Dangerous actions (remove an app, restore a backup, change domain) are set apart, explain what will happen and ask the person to type the name to confirm.
- **No dead ends.** Every error says what happened and what to do, with a button where one helps ("Try again", "Open Server > Mail").
- **Readable:** body text at least 15 px, AA contrast in both themes (the dark-theme blue contrast issue found in Contact gets fixed here for all apps), keyboard reachable, works at 200% zoom.
- **Previews before changes:** a recipe shows what it will do with a sample sale before it's switched on. Business > Branding shows a sample invoice and email.

### 3.7 Role names (agreed 5 Dec)

**Internal role IDs are fixed. What people see can be renamed by the Owner.**

| Where | Internal IDs | Shown by default |
|---|---|---|
| StudioHub (account) | `owner`, `admin`, `user` (was `member`) | Owner, Admin, User |
| Campaign | `owner`, `user` | Owner, User |
| Pages | `owner`, `user` | Owner, User |
| Timekeeper | `owner`, `user` | Owner, **Team member** |
| Forms | `owner`, `user` (was `member`) | Owner, User |
| Ledger | `owner`, `bookkeeper`, `accountant` | Owner, Bookkeeper, Accountant (read only) |
| Contact, Members, Groups | `owner`, `user` | Owner, User |

**Fixed IDs.**
- The everyday role's ID is always `user`. Code, APIs, events, permission checks, the hub's access records and logs use only the ID, so renaming a role never changes what anyone can do.
- An app adds roles beyond `owner` and `user` only when the work genuinely differs, as in Ledger. Roles are listed from most to least access (§4.1).
- "Member" isn't used as a staff role's default name. It belongs to Members' paying members (§12.2), and Groups' member list stays "People" (decided 4 Dec).

**Names the Owner can change.**
- Each app's manifest gives a default name for each role. Timekeeper's default for `user` is **Team member**, because the people who can be booked are the team.
- The Owner can rename any role except Owner, e.g. User → "Staff", or Team member → "Practitioner". Owner stays fixed, so messages like "Only owners can change settings" always make sense.
- A name is 1–30 characters and must be different from the app's other role names. **Reset to default** puts it back.
- **Standalone:** the names are set in the app's Settings (owner only) and stored with its settings.
- **In hub mode:** the hub holds the names, per account and app, under Business > Role names, with the hub's own roles at the top. They travel with the shared settings (a `roles` section, §5.1), so the app shows the same names. People, invites, emails, the app bar and the History screen all use the account's names, never the IDs.
- **Joining the hub:** an app's renamed roles are offered to the hub like any other setting (§5.4).

**Changes needed.**
- **Hub:** a migration changes `account_roles.role` from `member` to `user` (the CHECK constraint is rebuilt). It adds the role names to the account's settings.
- **Forms:** the ID changes from `member` to `user`. Forms migrates its local users, and for one release it still accepts `member` from an older hub. The hub rewrites existing Forms access when it registers the new manifest.
- **Timekeeper:** nothing changes except the default name. Whether someone can be booked stays Timekeeper's own setting per person, separate from their role.
- **Every app:** shows role names from its settings, with the manifest defaults when nothing has been changed.

### 3.8 Apps' own usability
The apps' own screens get a usability pass later, as a separate piece of work. This design only sets the shared parts they'll use (§3.2, §3.5, §3.6), so that pass starts from one kit.

---

## 4. Contract 2

Every feature below needs apps to declare a little more and answer a few more calls. **Contract 2 is additive:** the hub keeps working with contract 1 apps and simply leaves them out of the features they don't support.

### 4.1 Manifest additions

```json
{
  "slug": "ledger",
  "name": "Ledger",
  "version": "0.11.0",
  "contract": 2,
  "roles": [
    {"id": "owner", "name": "Owner"},
    {"id": "bookkeeper", "name": "Bookkeeper"},
    {"id": "accountant", "name": "Accountant"}
  ],
  "uses_settings": ["profile", "branding", "regional", "tax", "sending"],
  "events": [
    {"type": "invoice.paid", "summary": "Invoice {number} paid by {customer.name}", "feed": true}
  ],
  "actions": [
    {"id": "invoice.create", "name": "Create an invoice", "input": "schema/invoice.create.json", "returns": ["invoice_id", "number", "url"]}
  ],
  "stats": [
    {"id": "owed_to_you", "label": "Owed to you", "format": "money", "link": "/ledger/invoices?status=unpaid", "roles": ["owner", "bookkeeper"]}
  ],
  "search": true,
  "attention": true
}
```

- **Roles are listed from most to least access.** Teams (§11.1) depend on this order.
- **`uses_settings`** names the shared settings sections the app reads (§5).
- **`events`** lists what the app reports. `summary` is a template for the activity feed.
- **`actions`** lists what the hub may ask the app to do, each with a JSON Schema for its input.
- **`stats`** declares the figures the home screen shows, and for which app roles.

### 4.2 New app endpoints

These sit on the internal network only and are called with the hub's short-lived signed JWT, like today's `/_studio/` endpoints.

| Method and path | Purpose |
|---|---|
| `PUT /_studio/accounts/{a}/settings` | The account's shared settings, pushed when they change (with a version) |
| `POST /_studio/accounts/{a}/actions/{action}` | Do an action. Carries an `Idempotency-Key`, returns the declared outputs |
| `GET /_studio/accounts/{a}/stats` | Current figures for the declared stats (exists in contract 1, now used) |
| `GET /_studio/accounts/{a}/attention?user=` | Things needing someone's attention: `[{text, count, link, level}]` |
| `GET /_studio/accounts/{a}/search?q=&user=&limit=` | Search results the user may see: `[{title, subtitle, link, kind}]` |
| `GET /_studio/health` | Exists. Gains `checks` (database, disk, sending) for §8 |

For `attention` and `search`, the JWT also carries the user's ID and their role in that app. **The app filters results by role.** The hub never sees records a user couldn't open themselves.

**Standalone:** these endpoints aren't reachable without the hub's signed JWT, but the code behind them is what the app's own screens use: its own search box, its own home figures, its own "to do" list. `actions` are the same operations the app's public API already offers to API-key holders.

### 4.3 Events

Apps keep using `POST /_hub/api/apps/{app}/events`. Contract 2 standardises the body:

```json
{
  "id": "evt_01J…",
  "type": "invoice.paid",
  "account": "acme-bakery",
  "occurred_at": "2026-12-05T10:42:00Z",
  "actor": {"type": "customer", "email": "sam@example.com"},
  "data": { … },
  "caused_by": "run_01H…"
}
```

- **`id` is the app's own ID.** The hub ignores repeats, so apps can safely resend after a timeout.
- **`caused_by`** is set when the event came from an automation step, so loops can be stopped (§6.6).
- **People are always passed in one shape** (§4.4), so any app's event can feed Contact.

### 4.4 The shared Person shape

```json
{"email": "sam@example.com", "name": "Sam Lee", "phone": "+61 400 000 000",
 "company": "Lee Catering", "address": {"line1": "", "line2": "", "city": "", "region": "", "postcode": "", "country": "AU"},
 "contact_id": "per_…"}
```

`contact_id` is Contact's own id for the person (`per_…`), filled in once Contact knows them (§12.1). Until then, apps match on email.

---

## 5. Shared business settings

### 5.1 Sections

| Section | Fields | Used by |
|---|---|---|
| **profile** | Business name, trading name, email, phone, website, postal address | All apps |
| **branding** | Logo (light and dark), square icon, accent colour, email footer text | Campaign, Ledger, Pages, Forms, Timekeeper, Members |
| **regional** | Country, time zone, currency, date format, first day of week, financial year start | Ledger, Timekeeper, Members, Campaign |
| **roles** | The account's own names for each app's roles (§3.7) | All apps |
| **tax** | Tax name (GST, VAT, sales tax), registration number (ABN, NZBN/GST number, EIN), registered for tax yes/no, default rate | Ledger, Members, Pages shop |
| **sending** | How email leaves: SMTP, the Studio Apps SES relay, or a provider API key. From name and address, reply-to, verified domain status | All apps that send |
| **website** | The business site's origins (for CORS on apps' public endpoints), the site's address | Pages, Forms, Timekeeper, Members |

### 5.2 Rules

- **Every app keeps its own settings screens and storage** for the sections it uses. That's what it runs on standalone, and nothing is removed.
- **In hub mode the hub owns the values.** Only the owner, and admins if the owner allows, change them under **Business**.
- **Pushed, then pulled.** A change bumps the account's `settings_version` and queues a `settings` job for each app that declared that section. Apps also pull on start-up and hourly, sending the last version they saw, the same as the user sync.
- **The app writes what it receives into its own settings store,** marked "from StudioHub". Its screens show those fields read-only with a "Change in StudioHub" link. Fields the hub doesn't cover stay editable in the app.
- **Leaving the hub:** with `STUDIO_HUB=off`, the "from StudioHub" mark is ignored and the fields become editable again, holding the last values the hub sent.
- **A shared settings library** (`studioapps.settings`) gives every app the same section definitions, validation and storage table, so the field set can't drift between apps and the hub.
- **An app may override for its own reason,** and must say so on screen. Example: each set of books in Ledger can be a different entity with its own name and tax number. The hub's values are the default for new books.
- **Logos and icons** are stored by the hub in `/data/<account>/_hub/brand/` and served publicly at `/_hub/brand/{account}/logo.svg|png`, so emails and websites can link to them.

### 5.3 Sending email

One sending setup per account replaces a separate setup in each app.

- **Every app keeps its own sending setup** (SMTP, relay or provider key) and sends directly when standalone, exactly as now. The sending code is shared (`studioapps.mail`), so the hub and the apps send the same way.
- **In hub mode, transactional email goes through the hub by default.** This covers invoices, booking reminders, form notifications, receipts and invites. Apps call `POST /_hub/api/apps/{app}/accounts/{a}/mail` with the message, and the hub sends it with the account's sending settings. The secret stays in one place, and bounces and failures land in one log. The owner can switch one app back to its own sending setup if it needs a different one.
- **Branded emails come from Campaign's Notifications** (decided 27 Nov). When Campaign is installed, the hub hands each message to Campaign's Notifications as JSON with merge data, and Campaign sends it with the account's branding. Without Campaign, the hub sends a plain-text email with the sending settings, matching the 27 Nov fallback. Either way, apps make the same single call to the hub.
- **If the hub can't be reached,** the app queues the message and retries. It doesn't fall back to its own sending setup silently, because that setup may be stale.
- **Campaign keeps its own bulk sending,** because it needs batching, rate limits and per-provider handling. It receives the `sending` section, so it starts out set up, and the owner can give it a different provider.
- **Hosted:** each customer sends from their own domain (decided 1 Dec). The Business > Sending screen walks through the DNS records (SPF, DKIM, return path) using the Cloudflare API where the domain is on Cloudflare.
- The hub's own mail server for invites and resets (`/account/email`, self-hosted) becomes the server default. An account with no sending setup falls back to it.

### 5.4 Joining the hub with settings already in apps

Standalone apps will already hold business details, often slightly different in each app.

1. When an app is enabled for an account, the hub asks it for its current values (`GET /_studio/accounts/{a}/settings`).
2. **For empty hub sections,** the hub offers the app's values: "Ledger has your business name, ABN and logo. Use them for every app?"
3. **Where the hub already has values and the app's differ,** the owner sees both side by side and picks one per field. Nothing is overwritten until they confirm.
4. Ledger books with their own entity details are left alone (§5.2).

---

## 6. Cross-app automations

### 6.1 Model

```
Trigger (an app event, optionally filtered)
  → Step 1: action in app A   (inputs mapped from the event)
  → Step 2: action in app B   (inputs from the event and step 1's outputs)
  → …
```

- **Trigger:** one event type from one app, with optional conditions (field equals, contains, is empty, greater than).
- **Steps:** run in order. Each one is an action from an app's manifest, or one of the hub's built-in actions (§6.4).
- **Mapping:** each action input is a fixed value or a placeholder, e.g. `{{event.customer.email}}` or `{{steps.contact.contact_id}}`. There's no code and no expressions beyond placeholders and a few filters (`default`, `lower`, `date`).
- **An automation belongs to one account.** Owners and admins manage them under **Automations**.

### 6.2 Running

1. An event arrives and is stored (as now) with its `id`.
2. The hub finds the account's enabled automations for that event type and checks their conditions.
3. Each match creates an `automation_run`. Its steps run as hub jobs with the existing retry and back-off.
4. Each step is called with `Idempotency-Key: <run id>:<step number>`, so a retry never creates a second invoice.
5. If a step fails after its retries, the run stops and shows as failed on the run log and in Attention (§7.3). The owner can retry from the failed step or skip it.
6. Runs and their step inputs and outputs are kept for 90 days.

### 6.3 Who it runs as

Actions run as **the automation**, not as a person. Apps record "by automation: Website sale" as the author. An admin creating an automation can only use actions in apps where they hold a role that allows that action. This is checked when it's saved and again when it runs.

### 6.4 Built-in hub actions

| Action | What it does |
|---|---|
| `email.send` | Sends an email with the account's sending settings and branding (§5.3) |
| `webhook.post` | POSTs JSON to a web address, signed with an HMAC secret shown once |
| `wait` | Waits a set time (up to 30 days) before the next step |
| `notify` | Adds an item to Attention for chosen people or teams |

### 6.5 Recipes

Recipes are ready-made automations, switched on with one click and then editable. They ship with the hub and are only offered when the apps they need are installed.

| Recipe | Trigger | Steps |
|---|---|---|
| **Website sale** | Ledger `invoice.paid` for a sale made online (from a site built with Pages, or Members) | Contact `contact.upsert` → Ledger `invoice.send` or Campaign `notification.send` (receipt) → Campaign `list.subscribe` if the buyer opted in |
| **New booking** | Timekeeper `booking.created` | Contact `contact.upsert` + `note.add` → Ledger `invoice.create` with the booking as its `source` (and `paid: true` when it's paid as it's booked) |
| **Booking paid** | Ledger `invoice.paid` for a booking (`source.app` is Timekeeper) | Receipt: Ledger `invoice.send` or Campaign `notification.send` |
| **Form answer to contact** | Forms `response.received` (chosen form) | Contact `contact.upsert` → Campaign `list.subscribe` if the consent field is ticked → `notify` |
| **New member** | Members `member.joined` | Contact `contact.upsert` → Groups `groups.add_person` for the course's group → Campaign `series.enrol` (welcome series) |
| **Course completed** | Members `course.completed` | Campaign `notification.send` (congratulations, certificate link) |
| **Unsubscribe everywhere** | Contact `contact.consent_changed` | Campaign `contact.suppress` (Contact owns consent, decided 27 Nov) |

**Payments live in Ledger only** (decided 6 Dec). Timekeeper, Pages and Members never keep
payments. An invoice another app's sale leads to carries a `source` (`{app, id, name}`: the
booking or order), and `invoice.paid` carries it back, so "paid" can be matched to what was
sold. Booking and paying can happen in the same run: Timekeeper `booking.create` and Ledger
`invoice.create` with `paid: true`, in either order.

### 6.6 Guards

- **Loop guard:** an event with `caused_by` that leads back to the same automation is dropped. Chains stop at depth 3.
- **Rate guard:** at most 500 runs an hour per account by default. Beyond that, runs queue and the owner is told.
- **Pausing:** automations can be paused individually, or all at once for an account, e.g. while importing data.

### 6.7 Campaign Notifications as the template sender

Campaign's Notifications (decided 27 Nov) are offered to automations as the `notification.send` action: a designed email filled with merge data from the step's inputs. The hub's own `email.send` (§6.4) uses Notifications when Campaign is installed, and plain text when it isn't (§5.3).

### 6.8 Standalone

Automations need something in the middle, so the hub's engine is hub-only. Standalone apps still need to connect to each other, so:

- **Apps keep their own outgoing webhooks** (event → web address, signed), and their public APIs with API keys. Two standalone apps can be connected this way, as Forms → Campaign works today.
- **Direct links stay in the apps** where they exist, e.g. a Forms "add to Campaign list" setting with Campaign's address and API key.
- **Webhooks use the contract 2 event body** (§4.3), so the same event a standalone app sends to a webhook is the one it sends to the hub.
- **In hub mode** the app shows its direct links and webhooks as before, with a note that matching hub automations exist, so nothing runs twice by accident. When the owner turns on a recipe that does the same job as a direct link, the hub offers to switch the link off.

---

## 7. Live home dashboard

The Home screen uses the shell in §3.2: Needs attention in the left panel, app tiles and activity in the centre, and help or details on the right. Each person sees only what their access allows.

### 7.1 App tiles with figures
- Each tile keeps its icon and name, and adds one or two of the app's declared `stats` the person's role may see.
- **The hub fetches stats every 10 minutes** per account and app, and when the dashboard opens if the cached copy is older than 2 minutes. Results go in `app_stats`. A slow or broken app shows the tile without figures, never a broken page.
- The person can choose which figures each tile shows, from those their role allows.

### 7.2 Recent activity
- Built from events whose manifest entry has `feed: true`, using its `summary` template.
- Filtered to apps the person can open. An app can mark an event `roles: [...]` to narrow it further.
- The last 50, with a link through to the record. Kept 90 days.

### 7.3 Needs attention
Two sources, merged and sorted by level (`urgent`, `normal`, `info`):

- **From apps:** `GET …/attention?user=` per granted app, cached 2 minutes. Examples: overdue invoices, unread form answers, bookings waiting for approval, campaign bounces.
- **From the hub:** failed automation runs, an app that's down, an update ready (admins), no backup for 2 days (owner), invites not accepted after 7 days (admins), recovery requests waiting (admins), sending domain not verified (owner).

Items can be dismissed for a day. An item comes back if its count goes up.

### 7.4 Search (Ctrl/Cmd + K)
- **One box searches every app the person can open.** The hub fans out to each app's `search` endpoint in parallel with an 800 ms limit, then merges results grouped by app. A slow app's results appear late or not at all, and the box never waits for it.
- It also finds hub items: people, teams, settings pages, automations, and "Open Ledger".
- **The palette lives in `bar.js` too,** so Ctrl/Cmd + K works inside every app, not only on the dashboard. That's also where hub tabs would reuse it later.
- Recent searches are kept in the browser only.

### 7.5 Standalone

The combined dashboard is hub-only. Each app keeps its own home screen, search box and "to do" items, built on the same code the hub calls. Contract 2 doesn't ask any app to remove these in hub mode.

---

## 8. App health and logs

### 8.1 Health
- **Every minute** the hub calls each app's `/_studio/health`. On self-hosted and dedicated servers it also asks Docker for the container's state, restart count, memory and CPU.
- Results go in `app_health`. After 3 failures in a row the app is marked **down**, and owners and admins get an Attention item. They're emailed if it stays down for 15 minutes.
- **Apps** shows each app's status, version, uptime over 7 days, last error and the checks it reported (database, disk, sending).
- **Per-account problems** reported by apps, such as `migration_failed`, show against that account with the error text.

### 8.2 Logs
- **Self-hosted and dedicated:** owners and admins can view the last 500 lines of an app's container log, with a download button. The runner reads them through the Docker socket it already holds. Only reading logs is added. There's no command execution.
- **Hosted:** shared installs mix every account's lines, so customers don't see container logs. They see their account's events and errors instead. Studio Apps support sees full logs from the operator view.
- Lines matching common secret patterns (`password=`, `Authorization:`, keys) are masked before they're shown.

### 8.3 Closing the backup gap
- **Contract 2 rule:** anything belonging to one account lives in `/data/<account>/<app>/`. `/data/_apps/<app>/` holds only install-wide data, such as the app's copy of people and its API keys.
- **Ledger moves its list of books** into `/data/<account>/ledger/`, with a one-time migration. That makes per-account backups, restores and exports complete.
- **Self-hosted server backups** also snapshot `/data/_apps/` and `/data/_hub/`, so the whole server can be rebuilt from one backup set.
- **Standalone:** apps keep their own health endpoint, logs and backup/export features. The account folder layout works the same with or without the hub, so a standalone app's data can be moved under a hub, and back out, by copying its folder.

---

## 9. Server settings after setup

A new **Server** screen, for the owner on self-hosted and dedicated servers only:

| Setting | How it changes |
|---|---|
| **Domain** | Enter the new domain → the hub shows the DNS record and checks it (the wizard's check) → Caddy gets a certificate → the hub switches over, then recreates each app's container with the new base URL (new runner job `reconfigure_app`). The old domain redirects for 30 days |
| **Server mail** | The current `/account/email` screen moves here, gaining a **Send a test** button and the Studio Apps relay as an option |
| **Backups** | How often, how many to keep, and an off-site target chosen from a short list (S3-compatible, Backblaze B2, SFTP). This replaces `STUDIOHUB_BACKUP_COMMAND`, which stays as an advanced option. **Test** runs one upload now |
| **Updates** | For the hub and for each app: install automatically or notify only (decided 5 Dec for the hub, now per app as well), plus a preferred update window, e.g. 2–4 am local time |
| **Support access** | Moves here from People. Unchanged |

Settings now in environment variables that an owner might need to change move into `server_state`. The environment variable still wins if set, and the screen shows "set on the server" for those.

Hosted accounts see none of this. Custom domains for hosted accounts are an open question (§14).

---

## 10. Audit log and sessions

### 10.1 Audit log
- **Records every change made in the hub:** sign-ins (and failed ones), invites, role and grant changes, team changes, settings changes, installs and updates, automations created, changed or paused, backups, restores and exports, support access, 2FA changes.
- **Each entry stores** when, who (user, support, automation or system), what, the target, a before/after summary for settings, IP address and device.
- **History** lets owners and admins filter by person, kind and date, and export to CSV.
- **Apps keep their own audit trails.** The hub records automation step calls, so what an automation did in an app can be traced from the hub.
- Kept for 1 year. Secrets are never written to it.
- **Standalone:** apps' own audit trails and session handling are unchanged.

### 10.2 Sessions
- **Your name menu > Signed-in devices** lists your signed-in devices: browser and system (e.g. "Chrome on Mac"), approximate location from IP where available, first and last seen. You can end any one, or all others.
- **Admins** see the same list on each person's page and can end their sessions.
- Ending a session also tells the apps (the existing `revoke_sessions` job).
- New sign-in from a new device: optional email to the person ("Was this you?"), on by default for owners and admins.

---

## 11. Teams, two-factor sign-in and passkeys

### 11.1 Teams
- A team has a name and a set of app grants (app + role), e.g. **Front desk:** a role in Timekeeper, Forms and Contact; **Accounts:** Ledger Bookkeeper.
- People can be in several teams. **Their role in an app is the highest of their direct grant and all their teams' grants,** using the manifest's role order (§4.1).
- A person's page shows where each app role comes from ("Ledger: Bookkeeper, from team Accounts").
- Adding or removing someone from a team pushes the changes to apps like any grant change.
- Invites can put a new person straight into teams.

### 11.2 Two-factor sign-in
- **Authenticator apps (TOTP)** with 10 single-use recovery codes.
- **Owner policy:** 2FA optional, required for owners and admins, or required for everyone. When it becomes required, people set it up at their next sign-in.
- **The support user always needs 2FA.**
- **Recovery:** assisted recovery (exists) can also clear a person's 2FA. A self-hosted owner who's locked out runs `studiohub reset-2fa <email>` on the server. Hosted owners go through support.

### 11.3 Passkeys
- People can add passkeys under **your name menu > Security** and sign in with one instead of email and password.
- **A passkey counts as both factors,** so it satisfies a 2FA policy on its own.
- Built on WebAuthn (the `webauthn` Python package). Passkeys are tied to the hub's domain, so a domain change (§9) asks people to add them again. The screen warns about this before the change.

### 11.4 Standalone
- **Teams are hub-only.** Standalone apps keep their simple per-person roles.
- **2FA and passkeys live in `studioapps.auth`,** a shared library, so standalone apps can offer the same sign-in protection with their local login. Each app adopts it on its own schedule. In hub mode, an app's local login is the fallback for when the hub is down (design of 20 Nov), so a local login with 2FA keeps that fallback safe.

---

## 12. Hooks for Contact, Members and Groups

### 12.1 Contact owns people
- **Contact is the system of record for customers and contacts** in an account (decided 27 Nov). It declares `contact.upsert`, `contact.find`, `note.add`, `tag.add` and `contact.suppress` actions, and the `contact.created`, `contact.updated` and `contact.consent_changed` events.
- **When Contact is installed,** the hub offers the matching recipes and a one-time **Bring in existing contacts** run. It asks each app for its people (a contract 2 export action, `people.list`) and upserts them into Contact.
- **Other apps keep `contact_id`** on their customers once known, and still work without Contact installed, matching by email.
- Consent and do-not-send live in Contact. Campaign follows them through the **Unsubscribe everywhere** recipe.

### 12.2 Members and Groups: customer sign-in
Members' buyers and Groups' participants aren't the business's staff. They shouldn't be StudioHub users with grants, and there may be thousands of them. They do need **one sign-in across Members, Groups, Timekeeper's customer bookings and gated Pages content.**

Standalone Members and standalone Groups each need customer sign-in without any hub, so a hub-only customer realm can't be the whole answer.

**Recommendation: one shared library, used in two places.**
- **`studioapps.customers`** provides customer accounts, sign-in (magic link by email, password, passkey), sessions and recovery. It has its own tables (`customers`, `customer_sessions`, `customer_factors`), always separate from staff users, so staff and customers never share a session.
- **Standalone,** each app that needs it (Members, Groups, Timekeeper's customer bookings, Pages' gated content) runs the library itself, with its customers in its own folder. A standalone app's customers belong to that app.
- **In hub mode,** the hub runs the same library as the account's single customer store. Its sign-in page is `/_hub/customer/sign-in`, branded from Business > Branding, with its own cookie scoped so staff pages ignore it. Apps declare `customer_paths` in their manifest, e.g. `/members/library`, `/groups/`. The gateway checks the customer session on those paths and passes `X-Studio-Customer`, `X-Studio-Customer-Email` and `X-Studio-Customer-Name`. The apps then switch their own customer sign-in off, just as they do for staff login.
- **Joining the hub** merges each app's customers into the hub's store by email, the same way local staff logins are imported now. Customers keep their passwords, because both sides use the library's hash format, so nobody has to reset. Their passkeys are tied to the old address, so customers add them again.
- **Members decides what a customer can access,** such as products, memberships and courses. The hub, or the library standalone, only knows who they are. Groups asks Members, through a Members action, whether a customer may see a private group, or Groups keeps its own membership filled by automation (§6.5 **New member**).
- **Customers are linked to Contact** by `contact_id` when Contact is installed.

This is more work up front than letting Members own customer sign-in. But it means one implementation, and Timekeeper and Pages never depend on Members being installed.

### 12.3 Catalog slugs
Proposed paths, matching the plain app names: `/contact`, `/members`, `/groups`. These are added to the reserved usernames list now.

---

## 13. Data model changes

Migrations `008`–`015` in `hub.db`:

| Table | Key fields |
|---|---|
| `account_settings` | account_id, section, value (JSON), updated_at, updated_by |
| `accounts` (+) | `settings_version` |
| `automations` | id, account_id, name, trigger_app, trigger_type, conditions (JSON), status (on, paused), recipe, created_by, created_at |
| `automation_steps` | automation_id, position, app (or `_hub`), action, inputs (JSON) |
| `automation_runs` | id, automation_id, event_id, status, started_at, finished_at, failed_step, depth |
| `automation_run_steps` | run_id, position, status, input, output, error, attempts |
| `events` (+) | `app_event_id` (unique per app), `occurred_at`, `caused_by`, `feed_text` |
| `app_stats` | account_id, app_id, data (JSON), fetched_at |
| `app_health` | app_id, status, checks (JSON), container (JSON), checked_at, failures_in_row |
| `dismissed_attention` | user_id, key, until |
| `audit` | id, account_id, at, actor_type, actor_id, action, target_type, target_id, details (JSON), ip, user_agent |
| `teams`, `team_members`, `team_grants` | id, account_id, name / team_id, user_id / team_id, app_id, role |
| `mfa_factors` | id, user_id, kind (totp, passkey), secret or public key, name, created_at, last_used_at |
| `recovery_codes` | user_id, code_hash, used_at |
| `accounts` (+) | `mfa_policy` (optional, admins, everyone) |
| `customers`, `customer_sessions`, `customer_factors` | per §12.2, if agreed |

---

## 14. Hub API additions

Owner and admin screens (session plus CSRF, checked by account role):

| Area | Endpoints |
|---|---|
| Business | `GET/PUT /_hub/account/settings/{section}`, `POST /_hub/account/settings/branding/logo`, `POST /_hub/account/sending/test`, `GET /_hub/account/sending/dns` |
| Automations | `GET/POST /_hub/automations`, `GET/PUT/DELETE /_hub/automations/{id}`, `POST …/{id}/pause\|resume`, `POST /_hub/automations/try` (with a sample, nothing run), `GET /_hub/automations/runs`, `POST /_hub/automations/runs/{id}/retry\|skip`, `GET /_hub/automations/recipes`, `GET /_hub/automations/catalog` (every event and action available, with schemas) |
| Dashboard | `GET /_hub/me/home` (tiles, attention, activity in one call), `POST /_hub/me/attention/{key}/dismiss`, `GET /_hub/me/search?q=` |
| Health | `GET /_hub/server/health`, `GET /_hub/server/apps/{slug}/logs?lines=` |
| Server | `GET/PUT /_hub/server/settings`, `POST /_hub/server/domain` (start a change), `POST /_hub/server/backups/test` |
| Audit | `GET /_hub/audit?actor=&kind=&from=&to=`, `GET /_hub/audit.csv` |
| Sessions | `GET /_hub/me/sessions`, `DELETE /_hub/me/sessions/{id}`, `GET/DELETE /_hub/users/{id}/sessions…` |
| Teams | `GET/POST /_hub/teams`, `PUT/DELETE /_hub/teams/{id}`, `PUT/DELETE /_hub/teams/{id}/members/{user}`, `PUT/DELETE /_hub/teams/{id}/apps/{slug}` |
| Security | `POST /_hub/me/totp` (start, confirm), `DELETE /_hub/me/totp`, `POST /_hub/me/recovery-codes`, `POST /_hub/me/passkeys` (options, register), `DELETE /_hub/me/passkeys/{id}`, `POST /_hub/login/passkey`, `PUT /_hub/account/mfa-policy` |

Called by apps (app credential):

| Method and path | Purpose |
|---|---|
| `GET /_hub/api/apps/{app}/accounts/{a}/settings?version=` | Pull shared settings |
| `POST /_hub/api/apps/{app}/accounts/{a}/mail` | Send a transactional email with the account's sending settings |
| `POST /_hub/api/apps/{app}/events` | Exists. Contract 2 body (§4.3) |

---

## 15. Security

| Risk | Control |
|---|---|
| An automation used to do what its author can't | Actions are checked against the author's app roles when saved and when run; runs show "by automation" in apps |
| Automation loops or floods | `caused_by` loop guard, depth 3, 500 runs an hour per account |
| A step retried twice creates duplicates | `Idempotency-Key` per run step; apps store keys for 7 days |
| Search or attention leaks records | Apps filter by the user and role in the signed JWT; the hub never caches search results |
| Sending secrets spread across apps | In hub mode, transactional mail goes through the hub, and only Campaign receives sending credentials, over the signed internal call. Standalone apps hold only their own |
| Logs leak secrets or other accounts' data | Masking; hosted customers never see container logs |
| `webhook.post` used to reach internal services | Blocks private, loopback and link-local addresses and the Docker network; HTTPS only on hosted |
| Domain change breaks sign-in | Old domain redirects for 30 days; passkey warning first; the change can be undone within 30 days |
| Stolen password | Optional or required 2FA, passkeys, new-device emails, session list |
| Customer sessions reaching staff screens | Separate realm, separate cookie, gateway checks per path type |

---

## 16. Decisions (5 Dec 2026)

1. **Customer sign-in:** a shared `studioapps.customers` library, run by each app standalone and by the hub in hub mode (§12.2).
2. **Admins and business settings:** the owner decides per area. Sending and tax are owner-only by default.
3. **Transactional email:** goes through the hub in hub mode. Branded emails go through Campaign's Notifications, and plain text is used without Campaign (§5.3). Campaign keeps its own bulk sending.
4. **Custom domains for hosted accounts:** later, not in this phase.
5. **Stats refresh:** every 10 minutes, and when Home opens if the figures are older than 2 minutes.
6. **Retention:** automation runs are kept for 90 days, History for 1 year.
7. **Shared code** lives in a new repo, **studioappsorg/studioapps-common**:
   - the `studioapps.settings`, `.mail`, `.auth` and `.customers` Python packages;
   - the `@studioapps/ui` npm package.

   **No registry and no token.** GitHub Packages has no Python registry, and its npm registry needs a token even for public packages. Instead, each app pins a release of the public repo:
   - **pip:** `studioapps-common @ git+https://github.com/studioappsorg/studioapps-common@v0.1.0#subdirectory=python`
   - **npm:** the `.tgz` file attached to that GitHub release

   Anyone can install them with nothing set up: one press of play, CI and Docker builds alike.

---

## 17. Proposed order

Each step ends with something testable on the test server. The iterations doc will break these down.

| # | Step | Needs from apps |
|---|---|---|
| F0 | `@studioapps/ui` kit (toolbar, side panels, SettingsGate, empty states); hub moved onto the two-panel shell with the new toolbar | Apps adopt the kit during their usability pass |
| F1 | Contract 2 manifest parsing; History (audit log); signed-in devices | Nothing (hub only) |
| F2 | Shared business settings and transactional mail | Campaign and Ledger read settings first |
| F3 | Health, logs, backup gap, Server settings (domain, mail, backups, updates) | `health.checks`; Ledger moves its books list |
| F4 | Home dashboard: tiles, activity, attention | `stats`, `attention`, feed events in each app |
| F5 | Search palette on the dashboard and in `bar.js` | `search` in each app |
| F6 | Automations engine, built-in actions, run log | Actions and events in Ledger, Campaign, Forms, Timekeeper, Pages |
| F7 | Recipes | As F6 |
| F8 | Teams | Role order in manifests |
| F9 | 2FA and passkeys | Nothing |
| F10 | Contact hooks; customer sign-in realm (if agreed) | Contact, Members, Groups as they're built |

F0, F1 and F8–F9 need nothing from the apps, so they can run alongside app work on F2–F7.

**Every app step is tested twice:** in hub mode, and standalone with `STUDIO_HUB=off` (one press of play in VS Code), where the app's own screens must still do the job. The shared libraries (`studioapps.settings`, `studioapps.mail`, `studioapps.auth`, `studioapps.customers`) are built and tested standalone first, then used by the hub.

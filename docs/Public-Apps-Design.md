# Public apps: an app offered to the public at its own address, with Unified Sign-in

Status: design, 22 Dec 2026. Nothing built yet. (Replaces the earlier "Transparent mode" draft.)

## 1. What it's for

Some apps are a service the business offers **to the public**, not a tool for its team:
`wickedmail.email` giving anyone a mailbox, or a website builder people sign up to. The people
using them are the public. They should never see StudioHub, never be StudioHub users, and there
may be thousands of them.

The site owner still runs everything through StudioHub as now: installing, updates, backups,
Business settings, and each app's own admin screens with the bar. **StudioHub is involved for the
site owner (and their team) only.**

## 2. Decided

- **Self-hosted only**, one business per install. There's no multi-tenant hosting.
- **Per app:** an Owner makes an app public in StudioHub > Apps > *app* > **Offer to the public**.
  The others stay as they are.
- **Every public app sits under the business's domain**, at a name of its own:
  `inbox.wickedmail.email` (or the domain itself, `wickedmail.email`), `pages.acme.com`.
- **Unified Sign-in:** the public signs in at the address of the app they went to, in that app's
  look. It's one account across every public app of the business, so someone who signed in to
  Inbox is already signed in to Pages.
- **The public are the business's customers** in StudioHub's terms (Functional Design §12.2):
  the hub's existing customer store, `studioapps.customers`, kept apart from staff. They're not
  team members, take no seats, and never get a staff session.

## 3. Who uses what

| Who | Where | Signs in with | Sees StudioHub? |
| --- | --- | --- | --- |
| Owner and team | `studio.acme.com`, and each app's admin at `studio.acme.com/<app>` | Staff sign-in, as now | Yes: the bar, as now |
| The public | The app's own address, `inbox.wickedmail.email` | Unified Sign-in (customer accounts) | Never |

The public address shows only the public part of the app. The app's admin screens (Inbox's
Settings, Pages' site management for the business) are reached by the team through StudioHub.

## 4. Unified Sign-in

**What the public sees**

- Going to `inbox.wickedmail.email` without a session shows **Sign in to Inbox** at
  `inbox.wickedmail.email/sign-in`: the app's name, the business's logo and accent (Business >
  Branding), no StudioHub anywhere.
- Signing in: email and password, a passkey, or a link by email. Two-step with an authenticator
  app is offered in their account. **Forgotten your password?** sends a link.
- **Signing up** (§6), if the app allows it, is on the same page: **Create an account**.
- After signing in they're back where they were going, and signed in to every other public app of
  the business too.
- **Your account** (name, email, password, passkeys, two-step, sign out, delete my account) opens
  inside the app, at `<address>/account`, in the app's look.
- **Sign out** signs out of all the public apps.

**How it works**

- **The page is the hub's customer sign-in, served on the app's own host.** Each public app's
  site block sends `/sign-in`, `/account`, `/sign-up` and `/_hub/customer/*` to StudioHub,
  everything else through the gateway to the app (§5). StudioHub knows which app's name it's on
  from `X-Studio-App`, for the title and icon. Apps never see a password.
- **This is the existing customer sign-in** (`api/customers.py`, `/_hub/customer/sign-in`, magic
  links, passwords, passkeys) moved onto the app's host and given the app's name. It gains: sign-up
  (§6), the account page, and the authenticator app (the library has `studioapps.auth.totp`).
- **One cookie across the public apps.** The customer cookie (`studio_customer`) is set for the
  domain (`Domain=wickedmail.email`), so every public app's name sends it. The **staff** cookie
  stays host-only on StudioHub's address: a member of the public's session can never open a staff
  page, and the team's sessions never leave StudioHub's address.
- **Passkeys** are registered to the domain (`rp_id` `wickedmail.email`), so one passkey works on
  every public app's name.
- **Going back** after sign-in only goes to this install's public app names.
- **Apps with public pages already** (Members' member areas, Groups, Bookings' booking pages,
  Pages' gated content) use the same customer accounts, so a customer is one person across all of
  them, whichever address they signed in at.

**One thing to know:** a cookie for the domain goes to every host under it, including ones
StudioHub doesn't run (a website elsewhere on `www.`). It's only a customer session, never a
staff one, and `HttpOnly`, but StudioHub warns when other names under the domain point
elsewhere, and suggests a sub-zone (`*.apps.acme.com`) when they do.

## 5. Addresses and routing

Making an app public works like App addresses already do (`addresses.py`):

1. StudioHub shows the name it will use (default `<slug>.<domain>`, or the bare domain for a
   single-service business like `wickedmail.email`) and the DNS record; with a Cloudflare token it
   adds it.
2. **waiting** until the name points here, **certificate** while Caddy gets one, then **live**.

The name's site block:

```
inbox.wickedmail.email {
	import studio
	request_header -X-Studio-*
	@signin path /sign-in /sign-up /account /account/* /_hub/customer/*
	handle @signin {
		request_header X-Studio-App inbox
		reverse_proxy hub:8000
	}
	handle {
		forward_auth hub:8000 {
			uri /_hub/auth
			header_up X-Studio-App inbox
			copy_headers X-Studio-Account X-Studio-Account-Id X-Studio-Customer X-Studio-Customer-Email X-Studio-Customer-Name X-Studio-Customer-Csrf
		}
		reverse_proxy inbox-3f2a9c1e4b7d:8080
	}
}
```

On a public name the gateway check (`gateway.check`) only ever answers as a **customer** check:
the app's public paths, or a signed-in customer, or the sign-in page. Staff headers are never sent
there, and `/_studio/` is a 404. Inbox's mail names (`mail.`, `autoconfig.`, `autodiscover.`) don't
change.

## 6. Signing up

Each public app says in StudioHub how the public gets an account:

- **Anyone can sign up** (a public email service).
- **By invitation** from the team, or **with approval**: they ask, an Owner approves.
- **Customers only**: accounts are made elsewhere (by buying in Members), never on the sign-up page.

Sign-up asks for name, email and password, checks the email with a link, and has abuse checks:
a limit per address and per day, and a challenge the hub serves itself (no third-party CAPTCHA).
The app is told when someone signs up, so it can set them up (§7).

## 7. The apps

**Each public app**, in the shared library and its own code:

- Runs at the root of its own address (`STUDIO_BASE_PATH` empty, its public URL the new name),
  given by the runner, which re-creates its container when it's made public or private again.
- Reads the customer from `X-Studio-Customer`, as Members does now, and shows only its public part.
- Uses `<CustomerMenu />` from `@studioapps/ui` in its toolbar: Your account and Sign out, in the
  app's look. There's no bar on public names.

**Inbox, as a public email service** (`wickedmail.email`): this is the biggest change, because
Inbox's mailboxes today belong to staff.

- A customer gets **their own mailbox** on sign-up: `name@wickedmail.email`, chosen on the sign-up
  page, with the business's default size (Settings > Mailboxes).
- They get everything Inbox has for a person: mail, Contacts, Calendar, Files, Notes, My Vault,
  phone set-up, their own addresses and domains if the Owner allows. They don't get Settings.
- The Owner sees public mailboxes in Settings > Mailboxes, apart from the team's, and can suspend
  or delete them.
- **Sending limits** per public mailbox (messages per hour and per day), as public sign-up invites
  spam. Inbox holds mail over the limit and tells the Owner.
- Deleting their account closes their mailbox and deletes it after a grace period, with an export offered first.

**Pages, as a public website builder:** to be decided (§10). Either the public edits their own
site in Pages, or Pages stays the business's tool and only gated content uses customers.

## 8. Switching back

Making an app private again removes its public name (it redirects to the business's site for 30
days), re-creates the app with its usual env, and leaves its customers' accounts as they are.
Inbox keeps public mailboxes but stops new sign-ups.

## 9. Iterations

| # | What | Where |
| --- | --- | --- |
| P1 | Offer to the public: the setting, the name, DNS and certificate, the site block, customer-only gateway checks on public names, runner env and re-creating the container | StudioHub |
| P2 | Unified Sign-in: the customer sign-in served on each public app's host with the app's name; the domain-wide customer cookie; passkeys for the domain; the account page; the authenticator app for customers | StudioHub, studioapps-common |
| P3 | Signing up: the three ways, email check, abuse limits, the challenge, telling the app | StudioHub |
| P4 | `<CustomerMenu />` and running at the root, in `@studioapps/ui` and the shared library | studioapps-common |
| P5 | Inbox as a public service: mailboxes for customers, the sign-up address picker, public mailboxes in Settings, sending limits | Inbox |
| P6 | Pages, once §10 is settled | Pages |

## 10. Still to decide

1. **Pages for the public:** do members of the public build and edit their own sites in Pages, or
   does Pages stay the business's tool, with the public only signing in to see gated content?
2. **Is a public user of Inbox also a customer of the business's other apps** (booking, buying in
   Members) with the same account? This design says yes. The alternative is a separate set of
   accounts per public app.
3. **Sign-up for Inbox:** open to anyone, or invitation or approval only at first? Open sign-up
   for email needs the sending limits from day one.
4. **The address:** `inbox.wickedmail.email`, or the bare domain `wickedmail.email` for a business
   whose whole site is the service?

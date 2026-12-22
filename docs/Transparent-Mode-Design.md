# Transparent mode: each app at its own address, without the bar

Status: design, 22 Dec 2026. Nothing built yet.

## 1. What it is

StudioHub keeps doing everything it does now: who can use which app, roles, sign-in and two-step,
the Business settings, backups, updates and the catalog. Two things change for the people using
the apps:

- **No bar.** The strip across the top of every app (app switcher, search, Appearance, Your
  account, Sign out) doesn't appear.
- **Each app has its own address.** `inbox.acme.com`, `bookings.acme.com`, `pages.acme.com`
  instead of `studio.acme.com/inbox`. People bookmark the app they use; most never see StudioHub.

Owners still run the business at StudioHub's own address (`studio.acme.com`), which keeps its bar.

It's one setting for the install: **StudioHub > Settings > Apps > How people reach the apps**:

- **Through StudioHub** (as now): `studio.acme.com/inbox`, with the bar.
- **At their own addresses**: `inbox.acme.com`, no bar.

## 2. Decided

- **Self-hosted only.** There's no multi-tenant hosting, so there's one business per install and
  one domain. (The hosted code that exists stays switched off and isn't offered with this.)
- **Every app under the same domain** as StudioHub: StudioHub at `studio.acme.com`, the apps at
  `<name>.acme.com`. That lets one sign-in cookie cover them all (§4).
- **The default names** are the app's slug: `inbox.`, `bookings.`, `pages.`, `campaign.`,
  `ledger.`, `forms.`, `contact.`, `members.`, `groups.`. An Owner can change any of them.
  `mail.`, `autoconfig.` and `autodiscover.` are kept for Inbox's mail server and can't be used.

## 3. Addresses and routing

**Turning it on** works like App addresses already do (`addresses.py`), one name per installed app:

1. StudioHub lists the names it will use and the DNS records to add: one `A` record each, or a
   single wildcard `*.acme.com`, pointing at this server. With a Cloudflare token it adds them.
2. **waiting:** it checks each name every few minutes until it points here.
3. **certificate:** it adds the name's site block to the shared Caddy, which gets the
   certificate.
4. **live:** once it answers over https. Only when every app is live does StudioHub switch the
   apps over (§5), so nobody lands on a half-done change. An app installed later gets its name the
   same way before it's shown.

**Each name's site block** sends everything through the same sign-in check as now, with the app
named by the host instead of the path:

```
inbox.acme.com {
	import studio
	request_header -X-Studio-*
	forward_auth hub:8000 {
		uri /_hub/auth
		header_up X-Studio-App inbox
		copy_headers X-Studio-Account X-Studio-Account-Id X-Studio-User … X-Studio-Csrf
	}
	reverse_proxy inbox-3f2a9c1e4b7d:8080
}
```

`gateway.check` takes the app from `X-Studio-App` when Caddy sets it (Caddy strips any from the
browser), and from the first part of the path otherwise, as now. Public paths, app API keys,
customers' sign-in and `/_studio/` (always 404 from a browser) work the same.

**Business App addresses** (`members.swanriveryoga.com`) and Inbox's mail names (`mail.`,
`autoconfig.`, `autodiscover.`) don't change.

**The old addresses** (`studio.acme.com/inbox/…`) redirect to the new ones, keeping the rest of
the address, so bookmarks and links in old emails still work.

## 4. Signing in

StudioHub's session cookie is host-only today (`api/auth.py`): `studio.acme.com` alone gets it.
In transparent mode it's set for the whole domain (`Domain=acme.com`), so the browser sends it to
every app's name and the sign-in check sees it. It stays `HttpOnly`, `Secure` and `SameSite=Lax`.

- **Signing in:** going to `inbox.acme.com` without a session redirects to
  `studio.acme.com/sign-in?next=https://inbox.acme.com/…`. StudioHub's sign-in page (with
  two-step and passkeys) is shown in a plain look without the bar, and goes back to `next`.
  `next` must be one of this install's app names, so the page can't be used to send people
  elsewhere.
- **Passkeys** stay registered to `studio.acme.com`, where sign-in happens, so nothing about them
  changes.
- **Signing out** anywhere ends the session everywhere: there's one cookie.
- **Switching modes** ends everyone's sessions once, so no host-only cookie is left beside the
  domain-wide one. People sign in again.

**One thing to know (§9):** a cookie for `acme.com` goes to *every* host under it, including ones
StudioHub doesn't run, such as a website on `www.acme.com` hosted somewhere else. That host would
receive the sign-in cookie. The cookie can't be read by scripts there (`HttpOnly`), but that
server's owner could see it in its logs. StudioHub warns when the domain has other names pointing
elsewhere.

## 5. Each app: running at the root of its own address

Behind StudioHub, apps are given `STUDIO_BASE_PATH=/inbox` and a public URL ending in `/inbox`.
In transparent mode the runner gives them:

- `STUDIO_BASE_PATH=` (empty): the app is at the root of its host.
- `{public_url}` = `https://inbox.acme.com` in the catalog's `env` (Inbox's `INBOX_BASE_URL`).
- `STUDIO_HUB_MODE=transparent`.
- `STUDIO_HUB_PUBLIC_URL=https://studio.acme.com`, for links to "Your account" and sign-out.
- `STUDIO_APP_URLS` (JSON, slug → address), for links between apps.

These are environment variables, so switching mode re-creates each app's container, as an update
does (a few seconds each, one app at a time).

**Each app** already takes its base path from `STUDIO_BASE_PATH` and its public address from its
env, and the shared library already handles an empty base (that's how they run on their own). The
checks per app: links and redirects built from the base path, `<base href>`, cookies' paths, and
anything that hard-codes `/<slug>/`. Inbox first.

## 6. The bar's jobs, without the bar

The bar does five things. In transparent mode:

| The bar's | Transparent mode |
| --- | --- |
| App switcher | A small menu in each app's own toolbar listing the apps this person can use, with their addresses (`STUDIO_APP_URLS`, filtered by the sign-in check's answer) |
| Search everywhere (Ctrl/Cmd + K) | Kept: `search.js` still loads and opens over the page; there's just no button for it |
| Appearance | In the account menu below |
| Your account (password, two-step, passkeys) | In the account menu below |
| Sign out | In the account menu below |

**`bar.js` stays loaded** in every app, but in transparent mode it draws nothing: it still applies
the person's look (`look.js`), keeps the session alive, runs search, and opens the Appearance and
Your account boxes over the page when asked. It exposes `window.StudioHubBar.mode`,
`.openAccount()`, `.openAppearance()`, `.signOut()` and `.apps()`.

**`@studioapps/ui` gets `<HubMenu />`**: the person's name in the app's toolbar, opening Your
account, Appearance, the other apps, and Sign out, all through `window.StudioHubBar`. It shows
only in transparent mode, so an app adds it once and it does nothing otherwise. Apps then show
their own toolbar's full height (no `--studiohub-bar`).

## 7. Links between apps

Today an app links to another by path (`/contact/people/…`). The shared library gets
`appUrl(slug, path)`: `/<slug><path>` through StudioHub, `<address><path>` in transparent mode,
from `STUDIO_APP_URLS`. Each app's cross-app links move to it. Emails apps send (an invitation,
a booking) use the same.

## 8. Switching back

Choosing **Through StudioHub** again re-creates the apps with their old env, sends the app names to
`studio.acme.com/<slug>/…` for 30 days (so new bookmarks keep working), and ends sessions once.
The DNS records can stay.

## 9. Risks and checks

- **The cookie on other hosts under the domain** (§4). StudioHub lists the domain's names it can
  see (its own records, and the ones the Owner adds) and warns about any that point elsewhere.
  Where a business has a website elsewhere under the same domain, the safer set-up is apps under a
  name of their own, `*.apps.acme.com`. Settled before building: see §11.
- **Open redirect** on sign-in: `next` limited to this install's app names (§4).
- **CSRF:** unchanged. Apps take the token from `X-Studio-Csrf` per request, and `SameSite=Lax`
  still stops other sites' forms.
- **Frames:** apps allow framing by `'self'` behind StudioHub (for the bar's boxes). In
  transparent mode the boxes are on the app's own host too, so this stays `'self'`.

## 10. Iterations

| # | What | Where |
| --- | --- | --- |
| T1 | The setting, the app names, DNS checks and certificates; site blocks with `X-Studio-App`; the gateway check by host; redirects from the old addresses | StudioHub |
| T2 | Domain-wide cookie, sign-in page without the bar, `next` checks, sessions ended on switching | StudioHub |
| T3 | Runner env per mode (base path, public URL, `STUDIO_APP_URLS`) and re-creating containers on switch | StudioHub |
| T4 | `bar.js` transparent mode and its API; `<HubMenu />` and `appUrl()` in `@studioapps/ui` | StudioHub, studioapps-common |
| T5 | Inbox: runs at the root, `<HubMenu />`, cross-app links, checked end to end on a test server | Inbox |
| T6 | The other apps, one at a time, each released when it passes | Each app |

Until an app has done T6, it's shown through StudioHub's address even in transparent mode, with
the bar, so nothing breaks while the apps catch up.

## 11. Still to decide

1. **Apps at `<name>.acme.com` or `<name>.apps.acme.com`?** The first is what you described and
   is neater. The second keeps the sign-in cookie off the business's other hosts (§9).
   Recommendation: `<name>.acme.com` by default, with the warning, and `apps.` offered when other
   names under the domain point elsewhere.
2. **StudioHub's own address in transparent mode:** keep `studio.acme.com`, or something like
   `admin.acme.com`?
3. **Does the app switcher belong in each app's menu at all**, or is one app per bookmark enough?

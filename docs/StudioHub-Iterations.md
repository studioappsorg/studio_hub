# StudioHub — Iterations

20 November 2026 · Gavin

Thirteen iterations (0–12) take StudioHub from an empty repo to a hosted beta with MailStudio, then to self-hosted installs and the other Studio apps. Each iteration ends with something that runs and can be tested on the test server. Full design: StudioHub-Design.md.

> Open question: this order puts the hosted beta before the runner and self-hosted installs, the reverse of the design doc's build order.

## Phase 1 — Foundations

### Iteration 0: Skeleton

Goal: an empty StudioHub that runs with one press of play, built multi-account from day one.

- [ ] New repo on gitzone.net with the MailStudio project layout
- [ ] VS Code Run and Debug config: one press of play starts the server and opens the browser
- [ ] `hub.db` with WAL mode, `busy_timeout` and versioned migrations
- [ ] `/data/_hub/` layout; signing keys created on first run
- [ ] Dockerfile and compose file; deploys to the test server
- [ ] Linen light and navy dark theme from LedgerStudio

Done when: the container starts on the test server and serves a placeholder page.

### Iteration 1: Accounts, login and dashboard

Goal: an owner can create an account, sign in and see an empty dashboard.

- [ ] Tables: `accounts`, `users`, `account_roles`, `sessions`
- [ ] Lift signup and password code from ephemeralREST; hash with Argon2id
- [ ] Owner signup (single account for now), login, logout
- [ ] Session cookie: `HttpOnly`, `Secure`, `SameSite=Lax`; inactivity expiry
- [ ] CSRF tokens on every form
- [ ] Login rate limits per IP and email
- [ ] Dashboard at `/` showing an empty app list

Done when: an owner signs up, signs out, signs back in, and a wrong password is rate-limited.

### Iteration 2: Users, invites and grants

Goal: the owner manages users and decides who can open which app.

- [ ] Tables: `apps` (registered by hand for now), `grants`, `recovery_requests`
- [ ] `/account` screens: user list, invite, change role, suspend, remove
- [ ] Invite and password-reset emails through the SES-backed relay (or SMTP)
- [ ] Grant screen: per user, per app, role dropdown read from the app's manifest
- [ ] Assisted recovery: admin approves a reset
- [ ] Dashboard lists only the apps the user has a grant for
- [ ] "Sign out everywhere"

Done when: the owner invites a member, the member sets a password from the email and sees only the apps granted to them.

## Phase 2 — Apps join

### Iteration 3: Gateway and auth check

Goal: Caddy lets a request through to an app only after the hub says yes.

- [ ] Caddy config with `forward_auth` to `/_hub/auth` for every app path
- [ ] `/_hub/auth`: session + grant check, returns `X-Studio-*` headers or a redirect
- [ ] Caddy strips any `X-Studio-*` header sent by the browser
- [ ] "No access" page for signed-in users without a grant
- [ ] A tiny echo app at `/echo` that prints the headers it receives
- [ ] Test: forged headers from the browser never reach the app

Done when: a granted user sees their headers at `/echo`, an ungranted user gets "no access", and a signed-out user is sent to the login.

### Iteration 4: MailStudio retrofit

Goal: MailStudio runs under the hub at `/mail` and still runs on its own.

- [ ] `STUDIO_BASE_PATH`: routes, assets, redirects, cookie paths and fetches all respect it
- [ ] `STUDIO_HUB=on`: identity from headers, no login screen, headers accepted only from the gateway network
- [ ] `STUDIO_HUB=off`: today's local login and single folder, unchanged
- [ ] Manifest at `/_studio/manifest` and as an image label; `/_studio/health`
- [ ] Data read from `/data/<account>/mail/`
- [ ] Local users table, with users added on the spot from headers
- [ ] App bar via `/_hub/bar.js` with the app switcher
- [ ] Strict Content Security Policy

Done when: a user opens MailStudio from the dashboard with no second login, and the same build still runs standalone with one press of play.

### Iteration 5: Provisioning and sync

Goal: changes in the hub reach apps within seconds, and drift corrects itself.

- [ ] Tables: `jobs`, `events`; a job worker with retries and back-off
- [ ] App endpoints: provision, deprovision, `PUT` and `DELETE` user, sessions revoke
- [ ] Hub-signed short-lived JWTs for hub-to-app calls; `/.well-known/jwks.json`
- [ ] App credential created per install; hub API for apps (users list, accounts list, events)
- [ ] Change counter per account; hourly pull with "no change" replies
- [ ] Pull on app startup and after a failed push; "Resync now" button

Done when: a grant added in the hub shows in MailStudio within seconds, and a change made while MailStudio was stopped arrives once it restarts.

## Phase 3 — Hosted

### Iteration 6: Multi-account hosting

Goal: many companies share one hub and one MailStudio install, each on its own subdomain.

- [ ] `*.getstudioapps.com` wildcard certificate in Caddy
- [ ] Subdomain resolved to an account ID from the hub's table; unknown subdomains get a clean 404
- [ ] Public signup: username rules, reserved names, email verification
- [ ] Signup rate limits and basic junk-account checks
- [ ] MailStudio as one shared install: per-account folders, connection cache, idle close
- [ ] Lazy per-account migrations; a failed migration blocks only that account and is reported
- [ ] Background jobs (sending, schedules) loop over accounts with fair limits
- [ ] Test: two accounts never see each other's data

Done when: two test companies sign up, each uses MailStudio at its own subdomain, and neither can reach the other's data.

### Iteration 7: Local login migration

Goal: existing MailStudio users move onto StudioHub without losing access.

- [ ] App endpoints: list local users, delete a local user
- [ ] `local_imports` table
- [ ] Import local users with a grant matching their role; merge when the email already exists
- [ ] Notify the owner and admins with the imported list
- [ ] Password-reset email per imported user; resend from the users screen
- [ ] Delete the local login once the StudioHub password is set
- [ ] Local login turned off for hosted accounts

Done when: a self-installed MailStudio with three local users is imported, all three get reset emails, and their local logins disappear as they finish.

### Iteration 8: Backups and export

Goal: any account can be backed up, restored and moved out on its own.

- [ ] Scheduled snapshots per account with SQLite's online backup API
- [ ] Off-site copy and retention (target still to choose)
- [ ] Restore one account without touching others
- [ ] Account export: folder plus users and grants, zipped; import into another hub
- [ ] Account delete after a grace period

Done when: an account is restored from last night's snapshot, and an export imports cleanly into a second hub on the test server.

### Iteration 9: Security pass and hosted beta

Goal: a small group of real companies uses hosted StudioHub with MailStudio.

- [ ] Review against the design's security table: headers, cookies, CSRF, CSP, rate limits
- [ ] Automatic signing-key rotation
- [ ] Owner hand-over and support-user flow
- [ ] Monitoring: hub and app health, job failures, email delivery
- [ ] getstudioapps.com signup page linked to the hub
- [ ] Invite the first beta companies

Done when: beta companies are using MailStudio through StudioHub, and support can help them by being added as a user, with no server access.

## Phase 4 — Self-hosted and more apps

### Iteration 10: Runner

Goal: the hub installs, updates and removes apps itself.

- [ ] Runner module behind a job interface; fixed job types only
- [ ] `install_app`, `update_app` (side-by-side, health check, rollback), `remove_app`
- [ ] Routes added and removed through the hub's site file in the shared Caddy (originally Caddy's admin API)
- [ ] Images from the Studio Apps registry, pinned by digest and signature-checked
- [ ] Job log visible to the owner
- [ ] `update_hub` self-update with rollback

Done when: on the test server, the owner installs MailStudio from the hub, updates it to a new version, and a deliberately broken version rolls back on its own.

### Iteration 11: Bootstrap, image and setup wizard

Goal: a non-technical owner goes from a fresh VPS to a working dashboard.

- [ ] Bootstrap script: Docker, Caddy, StudioHub on fresh Ubuntu or Debian
- [ ] First boot: keys, database, one-time setup token in the provider console
- [ ] Setup wizard: token, domain, DNS check, certificate, owner account, email settings, pick apps
- [ ] Cloud-init version of the script
- [ ] Vultr snapshot or marketplace listing
- [ ] Recovery command for a locked-out self-hosted owner

Done when: a fresh Vultr VPS created with the cloud-init script reaches a working dashboard with MailStudio installed, with no SSH needed.

### Iteration 12: Retrofit the other apps

Goal: every Studio app works under StudioHub, hosted and self-hosted.

- [ ] LedgerStudio, including its several databases per account
- [ ] FormStudio, including how forms feed MailStudio and LedgerStudio across one account
- [ ] AstrologyStudio, once its charts in ephemeralREST are mapped to Studio accounts
- [ ] Each passes the iteration 4 checks: base path, headers, manifest, standalone mode

Done when: all four apps appear on the dashboard and in the app switcher, and each still runs standalone.

## Backlog

- Passkeys
- OIDC endpoints and pairing codes for Studio apps on other servers
- Remote agent, so a hosted hub can manage an owner's own VPS
- DashboardStudio, built on each app's stats endpoint
- Billing and plans
- One email in several accounts, with an account picker at login
- Dedicated per-company installs as a premium tier

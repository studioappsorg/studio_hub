# Hosted beta checklist

What's left to do by hand to put hosted StudioHub in front of the first beta companies. The code side of iteration 9 is done.

## Server

- [ ] A VPS for the hosted hub (separate from the yoohoo.network stack), with Docker and Caddy 2.10+ built with your DNS provider's module (for the wildcard certificate).
- [ ] DNS: `*.getstudioapps.com` and `start.getstudioapps.com` pointing at it. Leave `getstudioapps.com` and `www.` on the WordPress site.
- [ ] Caddyfile: `studiohub caddyfile --site "*.getstudioapps.com"`, plus a `tls` block for the DNS challenge.
- [ ] StudioHub settings:
  - `STUDIOHUB_HOSTED=1`
  - `STUDIOHUB_BASE_URL=https://getstudioapps.com`
  - `STUDIOHUB_SIGNUP_HOST=start.getstudioapps.com`
  - `STUDIOHUB_SMTP_*` pointing at the SES-backed relay (not a domain on the Spamhaus list)
  - `STUDIOHUB_MAIL_FROM="Studio Apps <hello@getstudioapps.com>"`
  - `STUDIOHUB_SUPPORT_EMAIL=support@getstudioapps.com`
  - `STUDIOHUB_STATUS_TOKEN=<a long random string>`
  - `STUDIOHUB_BACKUP_COMMAND` for an off-site copy (for example `rclone copy {path} b2:studio-backups/{account}`)
- [ ] MailStudio as one shared install:
  - `STUDIO_HUB=on`
  - `STUDIO_BASE_PATH=/mail`
  - `MAILSTUDIO_BASE_URL=https://{account}.getstudioapps.com/mail`
  - `STUDIO_APP_CREDENTIAL_FILE` from `studiohub register-app --credential-file`
- [ ] `studiohub register-app --manifest http://mail:8080/_studio/manifest --upstream http://mail:8080 --all --credential-file …`

## Monitoring

- [ ] An uptime check on `https://start.getstudioapps.com/_hub/health`.
- [ ] A check on `/_hub/status` with the status token, alerting when `ok` is false (apps not taking changes, emails failing, or an account without a backup for two days).

## The website

- [ ] A "Get started" button on getstudioapps.com linking to `https://start.getstudioapps.com/`.

## Before inviting anyone

- [ ] Sign up a test company end to end: email arrives, password set, MailStudio opens, a list saved.
- [ ] Restore that company from a backup, and download its export.
- [ ] Let support in from Account > People, sign in as support, then take the access away.
- [ ] Invite the first beta companies.

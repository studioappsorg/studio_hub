# StudioHub — Security review

Iteration 9, 20 November 2026. Each risk from the design's security table, what controls it, and the test that shows it.

| Risk | Control | Tested by |
| --- | --- | --- |
| A browser forges `X-Studio-*` headers | Caddy drops them (`request_header -X-Studio-*`); the hub always sends every header, so nothing unfilled leaks; apps believe them only from the gateway's addresses | `test_gateway_live.py::test_forged_headers_never_reach_the_app`, MailStudio `test_headers_from_anywhere_else_are_ignored` |
| An app reads another account's data | Account comes from the hub's own lookup of the host; apps validate the name and build paths from it alone | `test_hosted.py::test_accounts_are_kept_apart`, MailStudio `test_accounts_are_kept_apart`, `test_bad_account_names_are_ignored`, live iteration 6 run |
| A session used at another account's address | Host-only cookie; the hub checks the session's account against the address's, in the API and at the gateway | `test_hosted.py::test_accounts_are_kept_apart` |
| Cross-site request forgery | `SameSite=Lax` cookie; CSRF token on every change, checked by the hub and again by the app; only JSON bodies accepted, so other sites' forms can't drive the API | `test_auth.py::test_logout_needs_csrf_token`, `test_gateway.py::test_changes_need_the_csrf_token`, `test_security.py::test_only_json_bodies_are_accepted` |
| Cross-site scripting in one app reaching others (shared origin) | Session cookie `HttpOnly`; nonce-based Content Security Policy on the hub's pages and MailStudio's; the bar script uses `textContent`, never HTML | `test_security.py::test_pages_have_a_strict_policy`, MailStudio `test_page_knows_its_base_path_and_is_locked_down`, browser runs with no CSP errors |
| Clickjacking | `frame-ancestors 'none'` and `X-Frame-Options: DENY` on the hub; `frame-ancestors 'self'` on MailStudio (its preview frames itself) | `test_security.py::test_security_headers_everywhere` |
| Open redirect after sign-in | The gateway sends only a path; the web app follows `?next=` only for a path on this site, never `//…` or `/_hub` | `test_gateway.py::test_signed_out_page_redirects_to_sign_in` |
| A browser reaching an app's hub-only endpoints | The gateway answers 404 for `/<app>/_studio/…`; the endpoints also need a hub-signed token | `test_gateway.py::test_hub_only_endpoints_are_never_reachable`, MailStudio `test_only_the_hub_may_call` |
| Forged calls from "the hub" to an app | Ed25519-signed tokens, 2 minutes long, with the app as audience; keys fetched from the hub's JWKS | `test_sync.py::test_tokens_are_strict`, MailStudio `test_only_the_hub_may_call` |
| A signing key leaking | Keys live in `_hub/keys/` (0700, files 0600), never in images; replaced every 90 days, the previous one published until it's twice that age | `test_skeleton.py::test_signing_key_created_private_and_stable`, `test_security.py::test_signing_keys_rotate` |
| One app's credential used for another | Each install's credential is checked against its own app's hash | `test_sync.py::test_app_api_needs_its_credential` |
| One app reading another's data, or another account's through it | Each app runs as a user of its own, and its folders are open to that user alone; the hub, as root, never follows a link an app left | `test_walls.py`, `install/walls-test.py` |
| Password guessing | 10 failures per email and per address in 15 minutes; scrypt hashes; unknown emails take as long as known ones | `test_auth.py::test_wrong_password_is_rate_limited`, `test_unknown_email_and_wrong_password_look_the_same` |
| Finding out who has an account | Forgotten-password and recovery requests always answer the same way; both are limited to 5 an hour | `test_users.py::test_forgot_password`, `test_forgot_password_is_throttled` |
| Junk signups | Hidden field; 5 signups an hour per address and per email; nothing works until the emailed link is used | `test_hosted.py::test_signup_rules`, `test_signups_are_throttled` |
| Someone claiming a fresh server first | One-time setup token (iteration 11) | — |
| Docker socket access is root-equivalent | Only the runner touches it; fixed job types; images pinned by digest (iteration 10) | — |
| A mail server failing | Sending never breaks a request; failures are counted and shown in `/_hub/status`; invites say when their email didn't go | `test_security.py::test_email_failures_dont_break_anything` |
| An import writing outside its account | Paths with `..` or absolute paths are refused before anything is written | `test_backups.py::test_unsafe_exports_are_refused` |
| Losing data | Daily consistent backups, off-site command, restore that backs up first | `test_backups.py` |

## Things to know

- **Exports contain password hashes** (scrypt), so people can sign in after an import. Only owners can download one. Treat the zip like a password file.
- **The hub must only be reachable through Caddy.** It trusts `X-Forwarded-Host`, which Caddy sets itself and never takes from a browser. Bind the hub to `127.0.0.1` or keep it on Docker's internal network (`studioapps`, behind the shared Caddy); don't publish its port. The hub and the apps believe forwarded addresses only from the shared Caddy (`172.31.250.2`), so another container on that network can't fake its address (`install/server-test.sh` checks this).
- **Rate limits are per process.** That's right for one hub process; a second process would need a shared store.
- **Use Caddy 2.10 or newer.**

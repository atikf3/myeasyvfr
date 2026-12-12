# Private beta behind Cloudflare Access (no code)

Goal: only invited people can even load myEasyVFR, while it keeps its own
accounts for preferences, saved routes and private profiles. Cloudflare Access
sits in front of the site and asks for an email one-time PIN (or a Google /
Microsoft login) before any request reaches the server. The app doesn't change.

Status: **a plan, not set up yet** (hosting isn't chosen; see `HANDOFF.md` §3.1).
Cloudflare renames dashboard items often: check their current docs while doing it.

## Prerequisites

- The domain's DNS is on Cloudflare (proxied, orange cloud), or the server is
  reachable through a Cloudflare Tunnel (`cloudflared`; no open inbound ports,
  a good fit for the Oracle VM).
- A Cloudflare Zero Trust account. The free plan covers small teams (a user cap
  applies; check the current limit).

## 1. Serve web and API from one hostname (recommended)

Access protects hostnames with a cookie. If the API lived on a second hostname,
the browser's API calls would be cross-origin and would not carry the Access
cookie (the frontend doesn't send credentials cross-origin), so they would fail.
Avoid this by serving both from one origin:

- `https://brief.example.ch/` → the web container (port 3000)
- `https://brief.example.ch/api/` → the API container (port 8000), with the
  `/api` prefix stripped by the reverse proxy or tunnel ingress rule.

Then build the web image with `PUBLIC_API_BASE=https://brief.example.ch/api`,
and set `CORS_ORIGINS=https://brief.example.ch` (harmless when same-origin).

## 2. Create the Access application

In Zero Trust: **Access → Applications → Add → Self-hosted**.
- Domain: `brief.example.ch` (covers `/` and `/api/`).
- Identity: enable **One-time PIN** (email code). Optionally add Google or
  Microsoft as login methods.
- Policy: **Allow**, include **Emails** (list each invited pilot) or
  **Emails ending in** a club domain.
- Session duration: e.g. 24 h or a week, so pilots on iPads aren't asked daily.

Leave `/healthz` reachable only from inside (Docker healthchecks call it on
localhost, so they don't pass through Cloudflare anyway).

## 3. App settings behind Cloudflare

- `RATE_LIMIT_IP_HEADER=CF-Connecting-IP` in `.env`, so login rate limits apply
  per visitor rather than to the Cloudflare edge as a whole. Only set it if the
  API can't be reached except through Cloudflare (Tunnel, or a firewall that
  only admits Cloudflare's IP ranges).
- Admins: register in the app, then grant on the server with
  `docker compose exec api python -m app.admin grant <email>`.
- The app's own login stays: Access decides who may reach the site, the app
  account holds each pilot's data. A pilot signs in to both, once each.

## 4. Opening up later

To go public, delete the Access application (or switch the policy to
"Everyone"). Nothing in the app changes.

## Later, optional: single sign-on into the app itself

If logging in twice gets annoying, the API could trust the identity Access
already checked: Access adds a signed JWT header (`Cf-Access-Jwt-Assertion`)
to each request; the API would verify it against the team's public keys and
the application's audience tag, then find or create the matching app account.
That is real auth code (key fetching, audience checks, account linking) and
belongs in its own change with tests. Not needed for a private beta.

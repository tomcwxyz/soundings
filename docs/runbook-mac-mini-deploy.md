# Runbook: Mac mini smoke deploy

> **Status:** Phase 0. The stack here is a "does it route" smoke test, not a
> production deploy. Real serving happens after Phase 1.

## Prerequisites on the Mac mini

- Docker Desktop or Colima.
- A working `cloudflared` installation with a tunnel already terminating
  on this machine. (Existing Good Ship infra.)
- A spare hostname on your domain (e.g. `soundings.<your-domain>`) that is
  not already routed by another tunnel rule.

## One-time setup

1. Clone the repo and `cd soundings`.
2. Generate `.env` with a strong `POSTGRES_PASSWORD`:
   ```bash
   cp .env.example .env
   # Edit POSTGRES_PASSWORD to something other than the default.
   ```
3. Bring up the stack:
   ```bash
   make up
   make migrate
   make seed-light    # ~5 min on first run
   ```
4. Verify locally:
   ```bash
   curl -fsS http://localhost:8088/healthz
   ```
   You should see `{"status":"ok","checks":{...}}`.

## Wire up Cloudflare Tunnel

Edit `~/.cloudflared/config.yml` and **add** an additive rule above the
catch-all:

```yaml
ingress:
  - hostname: soundings.<your-domain>
    service: http://localhost:8088
  # …existing rules below, unchanged…
```

Restart cloudflared (process manager command depends on how it's installed
on this Mac mini — `sudo launchctl kickstart -k system/com.cloudflare.cloudflared`
or equivalent).

In `.env`, set `SOUNDINGS_CLIENT_IP_HEADER=CF-Connecting-IP` and restart the
server. Without it, every visitor looks the same and Ask's per-visitor limits
don't apply (the daily budget still does).

Verify externally:

```bash
curl -fsS https://soundings.<your-domain>/healthz
```

## Contributor sign-in

Organisations sign in with an emailed link. Set these in `.env` and restart the
server: `RESEND_API_KEY`, `SOUNDINGS_EMAIL_FROM`, `SOUNDINGS_ALERT_EMAIL`,
`SOUNDINGS_PUBLIC_SITE_URL` and `SOUNDINGS_CONTRIBUTOR_COOKIE_SECRET`. Then
reload the registers once, so there are contact details to check against:

```bash
make migrate
alias dc='docker compose -f infra/docker-compose.yml --project-directory .'
dc run --rm loader python -m soundings.loader.run --once charity_commission
dc run --rm loader python -m soundings.loader.run --once oscr
```

A link goes straight out if the address matches the organisation's contact
email or website on the register. Anyone else, including organisations on no
register, waits for you. You get an email for each. Check that the person
belongs to the organisation, for example by contacting it through its website,
then:

```bash
dc exec server python -m soundings.contribute.admin list
dc exec server python -m soundings.contribute.admin approve <request id>
dc exec server python -m soundings.contribute.admin reject <request id>
```

Approving emails them a link that lasts a day. After that they can ask for a new
link whenever they need one.

## Upgrading to the December 2026 release

Do this in order. Migrate **before** starting the new version: the app loads its
catalogue when it starts, and migration 0019 removes some entries that the new
version then puts back. If you migrate afterwards, restart the server.

```bash
alias dc='docker compose -f infra/docker-compose.yml --project-directory .'

# 1. Back up. Migrations 0017 and 0019 delete data and can't be undone.
dc exec -T postgres pg_dump -U soundings -Fc soundings > soundings-before-upgrade.dump

# 2. Add the new settings to .env (see .env.example).

# 3. Migrate, then start the new version.
dc build server ui
dc run --rm server alembic upgrade head
make restart-runtime

# 4. Reload figures that were corrected or are new. Population goes first, as the
#    deprivation figures are weighted by it.
for source in ons.mid_year_estimates ons.census2021 mhclg.imd2025 mhclg.imd2019 \
    ons.crime ons.affordability mhclg.live_tables ohid.fingertips \
    charity_commission oscr; do
  dc run --rm loader python -m soundings.loader.run --once "$source" || echo "FAILED: $source"
done

# 5. Restart, so the names of small organisations are read again.
dc restart server
```

## Rollback

`make down` stops the soundings stack but leaves cloudflared and the rest
of the existing infra untouched. To remove the public hostname, delete the
ingress rule from `~/.cloudflared/config.yml` and restart cloudflared.

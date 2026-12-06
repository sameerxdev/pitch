# Deploying PITCH backend to production

One Linux server runs everything with Docker Compose:

```
phone app ──HTTPS──▶ Caddy (:443, Let's Encrypt) ──▶ api (FastAPI, non-root) ──▶ mongo (auth on, not published)
                         └─ /media/* served read-only from the uploads volume
backup service ── mongodump every night ──▶ ./backups ──(you copy off-server)
```

The server must be on the **same network as the SMSGate phone** (see `SMS_OTP.md`).

## 1. Server prerequisites

- A small VPS or always-on machine (1 vCPU / 1–2 GB RAM is plenty to start), Docker Engine
  with the Compose plugin (v2.24+).
- A domain name with an `A` record pointing at the server (e.g. `api.pitch.pk`).
- Ports **80 and 443** open to the internet (Caddy needs 80 for the certificate challenge
  and redirects it to HTTPS). Nothing else needs to be open.

## 2. Configure `.env`

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # run once per secret
```

Set at least:

| Variable | Production value |
|---|---|
| `APP_ENV` | `production` (enables all safety checks; the API refuses to start on weak settings) |
| `PITCH_DOMAIN` | `api.pitch.pk` |
| `ACME_EMAIL` | an address for certificate expiry notices |
| `ALLOWED_HOSTS` | same as `PITCH_DOMAIN` |
| `CORS_ORIGINS` | `https://api.pitch.pk` (the app doesn't need CORS; keep it narrow) |
| `PUBLIC_MEDIA_BASE_URL` | `https://api.pitch.pk/media` |
| `JWT_SECRET`, `QR_SECRET` | two different random values (≥ 32 chars) |
| `MONGO_ROOT_PASSWORD`, `MONGO_APP_PASSWORD` | random, URL-safe |
| `AUTH_BYPASS_OTP` / `OTP_DEBUG` | `false` / `false` |
| `SMS_PROVIDER` | `smsgate`, plus `SMSGATE_URL`, `SMSGATE_USERNAME`, `SMSGATE_PASSWORD` |
| `PAYMENT_AUTO_COMPLETE` | decide with the payment rollout (see README → Payments) |

`TRUSTED_PROXIES` is set by `docker-compose.prod.yml` (Caddy's fixed address); don't set
it in `.env`.

## 3. Start

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps        # all Up / healthy
curl https://api.pitch.pk/health                                         # {"data":{"status":"ok"},...}
```

Always pass both `-f` files on the server. A plain `docker compose up` also loads
`docker-compose.override.yml`, which is the development setup (live code mount and reload).

Create the first admin as described in README → "Promoting a user".

### Upgrading from the old single-file setup

- The API now runs as user `app` (uid 10001). An `uploads_data` volume created by the old
  root container must be handed over once:
  `docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --user root api chown -R 10001:10001 /data/uploads`
- Existing Mongo volumes without users: see README → "Existing database volume".
- After deploying the security changes run, once:
  `docker compose ... exec api python -m app.reissue_qr_tokens` and
  `docker compose ... exec api python -m app.find_bad_numbers` (add `--fix` if it reports anything).

## 4. Backups

The `backup` service writes `./backups/pitch-<timestamp>.archive.gz` every night at
`BACKUP_HOUR_UTC` (default 22:00 UTC = 03:00 PKT) and keeps `BACKUP_KEEP_DAYS` (14) days.

Take one immediately:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup sh /backup.sh --now
```

**Copy backups off the server** — a backup on the same disk is lost with the server. Any
free option works, e.g. a nightly cron on your own machine:

```bash
rsync -a user@server:/path/to/pitch-backend/backups/ ~/pitch-backups/
```

or `rclone copy ./backups gdrive:pitch-backups` on the server (Google Drive's free tier is
enough for years of these archives).

### Restore (tested)

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup sh -c \
  'mongorestore --uri="$MONGO_URI" --archive=/backups/pitch-YYYYmmdd-HHMMSS.archive.gz --gzip --drop'
```

`--drop` replaces each collection with the backed-up copy. Uploaded photos live in the
`uploads_data` volume; back it up too if you can't afford to lose them
(`docker run --rm -v pitch-backend_uploads_data:/u -v "$PWD/backups":/b alpine tar czf /b/uploads.tgz -C /u .`).

## 5. Monitoring (free)

- **Uptime:** point a free monitor (UptimeRobot, Better Stack, healthchecks.io) at
  `https://<domain>/health` with alerts to your phone/email.
- **Container health:** `docker compose ... ps` shows `healthy`/`unhealthy` (the API image
  has a built-in healthcheck); `restart: unless-stopped` brings crashed services back.
- **Logs to watch:**
  `docker compose ... logs -f api | grep -E "SMS_SEND_FAILED|OTP SMS send failed|daily SMS cap|Rate limit reached|ERROR"`
  and `docker compose ... logs backup` for `BACKUP FAILED`.
- **Disk:** `df -h /` weekly, or a cron that mails you when usage passes 80%.

## 6. Security checklist

- [ ] `APP_ENV=production`; the API starts (it refuses weak secrets, OTP bypass/debug and the console SMS provider)
- [ ] `https://<domain>/docs` returns 404
- [ ] MongoDB isn't reachable from outside (`nc -zv <server-ip> 27017` fails)
- [ ] Only ports 80/443 (and SSH) open in the firewall
- [ ] A restore from backup has been tried once
- [ ] Backups are being copied off the server

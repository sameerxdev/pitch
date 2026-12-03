# PITCH Backend

Self-hosted backend for the **PITCH** mobile app. Implements the contract documented in
[`BACKEND_API_SPEC.md`](./BACKEND_API_SPEC.md).

- **Stack:** Python 3.12, FastAPI, MongoDB (PyMongo async API), JWT auth, Pydantic v2
- **Runtime:** Docker + docker-compose (API + MongoDB; Caddy HTTPS proxy + backups in production)
- **Base URL:** `http://localhost:8000/api/v1`
- **Interactive docs:** `http://localhost:8000/docs` (development only; disabled when `APP_ENV` isn't development)
- **Production:** see [`DEPLOY.md`](./DEPLOY.md)

---

## Quick start (Docker)

```bash
cd pitch-backend
cp .env.example .env
# Fill in MONGO_ROOT_PASSWORD and MONGO_APP_PASSWORD (compose refuses to start without them):
python -c "import secrets; print(secrets.token_urlsafe(32))"
docker compose up --build
```

`docker compose up` loads `docker-compose.yml` plus `docker-compose.override.yml` (development:
code mounted read-only with auto-reload). Production uses `docker-compose.prod.yml` instead —
see [`DEPLOY.md`](./DEPLOY.md).

This starts:

- `pitch-api`  → FastAPI on `:8000` (all interfaces by default so phones on the LAN can
  reach it), running as the unprivileged `app` user
- `pitch-mongo` → MongoDB with authentication, reachable only from this machine on
  `127.0.0.1:27017`. On first start it creates the root user and a least-privilege
  `MONGO_APP_USERNAME` (readWrite on `MONGO_DB` only) that the API connects with
  (`docker/mongo-init/01-create-app-user.js`).

**Existing database volume (created before auth was added):** the init script only
runs on an empty volume. Either reset it in development (`docker compose down -v`, then
re-seed), or create the users once on the existing data — while no users exist MongoDB
allows this from inside the container:

```bash
docker compose exec mongo mongosh admin --eval \
  'db.createUser({user: process.env.MONGO_INITDB_ROOT_USERNAME, pwd: process.env.MONGO_INITDB_ROOT_PASSWORD, roles: ["root"]})'
docker compose exec mongo sh -c 'mongosh -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" \
  --authenticationDatabase admin /docker-entrypoint-initdb.d/01-create-app-user.js'
```

**Existing uploads volume:** the API now runs as the unprivileged user `app`
(uid 10001), but a `uploads_data` volume created by the old root container is
root-owned, so uploads would fail. Hand it over once:

```bash
docker compose run --rm --user root api chown -R 10001:10001 /data/uploads
```

Health check:

```bash
curl http://localhost:8000/health
```

Uploaded photos are served from `http://localhost:8000/media/...` and persisted in
a Docker volume (`uploads_data`).

---

## Local (non-Docker) development

```bash
cd pitch-backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# point at your own Mongo
export MONGO_URI=mongodb://localhost:27017
export MONGO_DB=pitch
export UPLOAD_DIR=$(pwd)/uploads

uvicorn app.main:app --reload --port 8000
```

### Tests

The suite runs the API against a real MongoDB (one throwaway database per run):

```bash
pip install -r requirements.txt && pip install -r requirements-dev.txt
docker run -d --rm -p 127.0.0.1:27017:27017 mongo:7
pytest                                   # TEST_MONGO_URI defaults to mongodb://localhost:27017
```

### Dependencies

`requirements.in` lists the direct dependencies; `requirements.txt` is the locked,
hash-pinned set the image installs. To change a version, edit `requirements.in` and run
`pip-compile --generate-hashes --strip-extras -o requirements.txt requirements.in`.

---

## Project layout

```
app/
  main.py                   FastAPI app + lifespan
  core/
    config.py               Settings (env-driven)
    database.py             Mongo client + index bootstrap
    security.py             JWT + token helpers (access, refresh, QR)
    dependencies.py         get_current_user, role gates
    envelope.py             { data, error, meta } response/error formatters
    exceptions.py           AppError + shortcuts
  schemas/                  Pydantic request/response models
  services/                 Business logic (auth, slots, bookings, payments, reviews, ...)
  api/v1/                   Routers (auth, users, grounds, bookings, payments, reviews, manager, owner)
  utils/
    ids.py                  ObjectId helpers
    files.py                Image upload handling
```

All endpoints are mounted under `${API_V1_PREFIX}` (default `/api/v1`).

---

## Authentication flow

1. `POST /api/v1/auth/request-otp` with `{ "phone": "+923001234567" }`.
   - Generates a 6-digit OTP and sends it by SMS (see [`SMS_OTP.md`](./SMS_OTP.md)).
     In **development** the OTP is also returned in the response as `debug_otp`
     (controlled by `OTP_DEBUG`); turn that off in production.
2. `POST /api/v1/auth/verify-otp` with `{ "phone": "...", "otp": "123456" }`.
   - On first verification a `users` record is created with role `player`.
     A manager invite for that phone is shown in the app; the role only changes
     to `manager` once the person accepts it.
   - Returns `{ access_token, refresh_token, user }`.
3. Send `Authorization: Bearer <access_token>` on subsequent calls.
4. Refresh via `POST /api/v1/auth/refresh` with the refresh token. The previous
   refresh token is invalidated on rotation.

### Promoting a user to `ground_owner`

There is no owner self-signup. Once an admin exists, promotion is done from the
admin app's **Users** tab (`PATCH /admin/users/{id}` with `{"role": "ground_owner"}`).

To bootstrap the very first `admin` on a fresh deployment, promote a user via Mongo:

```bash
docker compose exec mongo sh -c 'mongosh -u "$MONGO_APP_USERNAME" -p "$MONGO_APP_PASSWORD" \
  --authenticationDatabase "$MONGO_DB" "$MONGO_DB" \
  --eval "db.users.updateOne({ phone: \"+923001234567\" }, { \$set: { role: \"admin\" } })"'
```

The dev seed (`python -m app.seed`) already creates one at `+923000000001`.

Managers are assigned implicitly: when an owner calls
`POST /owner/grounds/{id}/managers` with a phone, the user is created (if
needed) with role `manager` on next OTP verification.

---

## Slot lifecycle & background jobs

```
available → on_hold  (POST /bookings)
on_hold   → available (hold expires or POST /bookings/{id} DELETE)
on_hold   → booked   (payment webhook completes)
available ↔ blocked  (manager / owner)
```

A background task (see `app/services/jobs.py`) runs every 60 seconds and:

- Releases slot holds whose `hold_expires_at` is in the past
- Cancels the matching booking with `cancellation_reason = "Hold expired"`
- Marks `confirmed` bookings as `no_show` once their slot ended more than 2 hours
  ago, so unattended bookings don't sit in `confirmed` forever and distort analytics
- Sends one "your game starts soon" push for each `confirmed` booking whose slot starts
  within `REMINDER_LEAD_MINUTES` (Pakistan time); `reminder_sent_at` makes it once-only

---

## Payments

`POST /payments/initiate` creates a payment record and returns a stub
`payment_url`. In production, wire JazzCash/Easypaisa here and let their
gateway hit:

- `POST /api/v1/payments/webhooks/jazzcash`
- `POST /api/v1/payments/webhooks/easypaisa`

with `{ payment_id, gateway_txn_id, status, signature }`.

**Webhook guard (interim).** Each request must carry `X-Webhook-Secret` matching
`PAYMENT_WEBHOOK_SECRET`; a wrong or missing header gets `401`, and with the setting
empty every webhook gets `403 WEBHOOKS_DISABLED`. Real gateways sign the body
instead, so replace this with each provider's signature check when wiring them.

On webhook `status: "completed"` the server:

1. Marks payment `completed`
2. Issues a signed QR token (`booking.qr_token` / `booking.qr_code`)
3. Transitions booking → `confirmed`
4. Transitions slot → `booked`

Payment state rules:

- A booking has at most one `pending` payment; calling `/payments/initiate` again
  reuses it (switching the method if needed).
- If a payment completes after its booking is no longer `on_hold` (hold expired,
  cancelled, or already paid), the payment is still recorded as `completed` but the
  booking is left alone and the payment is flagged `requires_refund: true`.
- A `failed` notice only applies to a `pending` payment; a `completed` notice for a
  `refunded` payment is refused (`422 INVALID_PAYMENT_STATE`).

The client polls `GET /payments/{payment_id}` every 3s (timeout 5 min) until
status is `completed` or `failed`.

---

## QR check-in

Managers scan the player's QR token and call:

```
POST /api/v1/bookings/{booking_id}/arrive
{ "method": "qr", "qr_token": "<token from QR>" }
```

The server validates:

| Code                       | Condition                                            |
|----------------------------|------------------------------------------------------|
| `INVALID_QR_TOKEN`         | Token signature/subject mismatch                     |
| `QR_WRONG_GROUND`          | Token issued for a different ground                  |
| `QR_OUTSIDE_TIME_WINDOW`   | Outside ±30 min of slot start                        |
| `ARRIVAL_ALREADY_CONFIRMED`| Booking already `arrived`                            |

Manual check-in uses the same endpoint with `method: "manual"` (no token).

Then complete the booking with collected remainder:

```
POST /api/v1/bookings/{booking_id}/complete
{ "payment_method": "cash", "amount_received": 4000 }
```

---

## Environment variables

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `development` | `development` enables dev fallbacks for secrets; any other value (e.g. `production`) enforces them |
| `API_V1_PREFIX` | `/api/v1` | Route prefix |
| `CORS_ORIGINS` | `*` | Comma-separated list |
| `ALLOWED_HOSTS` | `*` | Host names the API answers to; set to your domain in production |
| `TRUSTED_PROXIES` | — | Proxies whose `X-Forwarded-For` is trusted for client IPs (set by `docker-compose.prod.yml`) |
| `RATE_LIMIT_ENABLED` | `true` | Rate limits and abuse controls; limits listed in `.env.example` and the API spec §1.2.1 |
| `MONGO_URI` | `mongodb://mongo:27017` | Mongo connection string |
| `MONGO_DB` | `pitch` | Database name |
| `JWT_SECRET` | — | Signs access/refresh tokens. **Required outside development** (random, ≥ 32 chars); the app refuses to start otherwise |
| `QR_SECRET` | — | Signs gate QR tokens; same rules as `JWT_SECRET` and must differ from it |
| `QR_TOKEN_GRACE_HOURS` | `6` | QR tokens expire this long after the slot ends |
| `ACCESS_TOKEN_TTL_MINUTES` | `60` | |
| `REFRESH_TOKEN_TTL_DAYS` | `30` | |
| `OTP_LENGTH` | `6` | |
| `OTP_TTL_SECONDS` | `300` | |
| `OTP_MAX_ATTEMPTS` | `3` | Lockout after this many wrong tries |
| `OTP_RESEND_COOLDOWN_SECONDS` | `30` | Min gap between codes for one phone |
| `OTP_MAX_REQUESTS_PER_HOUR` | `5` | Hourly cap per phone |
| `OTP_DEBUG` | `true` | Return generated OTP in response (dev only) |
| `AUTH_BYPASS_OTP` | `true` | Accept any code; skips throttling. **Disable in production** |
| `SMS_PROVIDER` | `console` | `console` logs the OTP; `smsgate` sends it via the SMSGate phone. See [`SMS_OTP.md`](./SMS_OTP.md) |
| `SMSGATE_URL` | — | Phone's Local Server address, e.g. `http://192.168.1.50:8080` |
| `SMSGATE_USERNAME` / `SMSGATE_PASSWORD` | — | Shown in the SMSGate app |
| `SMS_TIMEOUT_SECONDS` | `10` | Per-request timeout when calling the phone |
| `PAYMENT_AUTO_COMPLETE` | `true` | Settle payments without a gateway. **Disable in production** |
| `PAYMENT_WEBHOOK_SECRET` | — | Required `X-Webhook-Secret` value for payment webhooks; empty = webhooks refused |
| `HOLD_DURATION_SECONDS` | `600` | 10 min hold window |
| `PLAYER_MAX_BOOKING_DAYS_AHEAD` | `14` | |
| `QR_SCAN_WINDOW_MINUTES` | `30` | |
| `REMINDER_LEAD_MINUTES` | `60` | "Your game starts soon" push this long before a confirmed slot; `0` disables |
| `MAX_GROUND_PHOTOS` | `8` | |
| `MAX_REVIEW_PHOTOS` | `3` | |
| `MAX_UPLOAD_BYTES` | `5242880` | Per-photo size cap (5 MB) |
| `MAX_REQUEST_BYTES` | `47185920` | Any request body (45 MB); set the proxy's `client_max_body_size` to match |
| `UPLOAD_DIR` | `/data/uploads` | Persisted via Docker volume |
| `PUBLIC_MEDIA_BASE_URL` | `http://localhost:8000/media` | Used in returned photo URLs (production: `https://<domain>/media`, served by Caddy) |
| `PUSH_ENABLED` | `true` | Send pushes via Expo's push service |
| `EXPO_PUSH_URL` | `https://exp.host/--/api/v2/push/send` | Expo push endpoint |
| `PUSH_TIMEOUT_SECONDS` | `8` | Per-request timeout for push sends |
| `EXPO_ACCESS_TOKEN` | — | Expo "enhanced push security" token; when enabled in the Expo project only our server can push to PITCH devices |

---

## Endpoint index

All endpoints match the contract in [`BACKEND_API_SPEC.md`](./BACKEND_API_SPEC.md). Highlights:

- **Auth**: `POST /auth/request-otp`, `POST /auth/verify-otp`, `POST /auth/refresh`, `POST /auth/logout`
- **Users**: `GET/PATCH/DELETE /users/me`
- **Player browse**: `GET /grounds`, `GET /grounds/{id}`, `GET /grounds/{id}/slots`, `GET /grounds/{id}/reviews`
- **Player bookings**: `POST/GET /bookings`, `GET/DELETE /bookings/{id}`
- **Payments**: `POST /payments/initiate`, `GET /payments/{id}`, `POST /payments/webhooks/{provider}`
- **Reviews**: `POST /reviews`, `POST /reviews/{id}/reply`
- **Manager**: `GET /manager/grounds`, `GET/PATCH /manager/grounds/{id}/slots[...]`, `POST /manager/grounds/{id}/slots/apply`, `GET /manager/grounds/{id}/bookings[/{bid}]`, `POST /bookings/{id}/arrive`, `POST /bookings/{id}/complete`, `GET /manager/grounds/{id}/reviews`
- **Owner**: `GET/POST /owner/grounds`, `GET/PATCH /owner/grounds/{id}`, `GET/PATCH /owner/grounds/{id}/slots[...]`, `POST /owner/grounds/{id}/slots/apply`, `GET/POST/DELETE /owner/grounds/{id}/managers[...]`, `GET /owner/analytics`, `GET /owner/grounds/{id}/reviews`
- **Admin**: `GET /admin/analytics`, `GET /admin/grounds`, `PATCH /admin/grounds/{id}[/verify]`, `GET/PATCH /admin/users[/{id}]`, `GET/PATCH /admin/reviews[/{id}]`

Open `/docs` for the full interactive schema.

---

## Data model (Mongo collections)

| Collection | Notes |
|---|---|
| `users` | `phone` unique, `role` |
| `grounds` | `owner_id`, `status`, rates, geo, `photos[]`, `facilities[]` |
| `slots` | unique `(ground_id, date, start_hour)`; status, price, hold_expires_at |
| `bookings` | per-slot booking; `qr_token` (unique sparse), `status` |
| `payments` | per-booking; `status` |
| `reviews` | per-booking unique; ratings + reply |
| `manager_assignments` | invites: `status` pending/active/declined/removed; one open invite per `(ground_id, manager_id)`; supports phone-only invites |
| `rate_limits` | rate-limit counters, TTL via `expires_at` |
| `otp_codes` | per-phone, TTL via `expires_at` index |
| `refresh_tokens` | per-user, TTL via `expires_at` index |

Indexes are created automatically on startup (see `app/core/database.py`).

---

## Notes & limitations

- **OTP SMS** is sent through an Android phone running SMSGate in Local Server
  mode on the same network as the server — no paid provider. Setup, failure
  behaviour and operating notes are in [`SMS_OTP.md`](./SMS_OTP.md). For
  production set `SMS_PROVIDER=smsgate`, `OTP_DEBUG=false` and `AUTH_BYPASS_OTP=false`.
- **Payment gateways** are stubbed. The webhook endpoints are guarded only by a
  shared secret header, not the gateways' own signatures. `PAYMENT_AUTO_COMPLETE=true`
  settles payments immediately so the client's polling flow works in development —
  disable it and wire signature verification before going live.

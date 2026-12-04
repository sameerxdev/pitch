# PITCH — Mobile App

Cricket ground booking platform for Pakistan. React Native (Expo) mobile app.

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Mobile | React Native + Expo SDK 58 |
| Language | TypeScript (strict mode) |
| Routing | Expo Router (file-based) |
| State | Zustand (auth/manager) + TanStack Query (server state) |
| HTTP | Axios (custom JWT interceptor) |
| Styling | NativeWind (Tailwind CSS) |
| Auth | Custom JWT via SecureStore (no Supabase) |
| Payments | JazzCash + Easypaisa (payment_url redirect) |
| Push | Expo push service (FCM on Android / APNs on iOS underneath) |
| QR | react-native-qrcode-svg + offline cache in SecureStore |

## Setup

```bash
cd pitch-mobile

# Install dependencies
npm install

# Copy env file
cp .env.example .env
# Edit .env with your backend API URL

# Start dev server
npx expo start
```

## Environment Variables

| Variable | Description |
|----------|-------------|
| `EXPO_PUBLIC_API_BASE_URL` | Your self-hosted API base URL (e.g. `http://192.168.1.x:8000/api/v1`). Release builds refuse to start unless it is `https://` |
| `EXPO_PUBLIC_PERSIST_AUTH_SESSION` | `true` keeps users signed in between launches. Default: off in dev, on in release builds |

Build-time only (EAS environment variables / secrets, read by `app.config.ts`):

| Variable | Description |
|----------|-------------|
| `EAS_PROJECT_ID` | expo.dev project id; needed for builds, updates and push tokens |
| `GOOGLE_MAPS_API_KEY` | Maps SDK for Android key, so the Explore map and the owner's location picker render in Android builds |
| `GOOGLE_SERVICES_JSON` | EAS *file* secret with `google-services.json` (Firebase), needed for Android push |

## Project Structure

```
pitch-mobile/
├── app/                    # Expo Router file-based screens
│   ├── _layout.tsx         # Root layout + auth gate
│   ├── (auth)/             # Login, OTP, profile setup
│   ├── (player)/           # Browse, slot booking, QR, reviews
│   ├── (manager)/          # Slot management, QR scan, completion
│   ├── (owner)/            # Analytics, ground CRUD, slots, managers
│   └── (admin)/            # Platform overview, verification, users, moderation
├── src/
│   ├── api/                # Axios API modules + TypeScript types
│   ├── stores/             # Zustand stores (auth, manager)
│   ├── hooks/              # TanStack Query hooks
│   ├── components/         # Reusable UI and domain components
│   ├── utils/              # format, validators, storage, notifications
│   └── constants/          # colors, routes, config
└── assets/                 # Fonts, images
```

## User Roles

| Role | Entry Point | Key Screens |
|------|------------|-------------|
| Player | `/(player)/` | Browse, Slots, Booking, Pay, QR Gate, Reviews |
| Manager | `/(manager)/ground-select` | Home, Bookings, Slots, QR Scan, Completion, Reviews |
| Ground Owner | `/(owner)/` | Analytics, Ground CRUD, Slots, Manager Management, Reviews |
| Admin | `/(admin)/` | Platform overview, Ground verification, Users, Review moderation |

All four roles run entirely on the live API — there is no demo/seed data path in
the app. Point `EXPO_PUBLIC_API_BASE_URL` at a running `pitch-backend` and sign in.

## Self-Hosted Notes

- **No Supabase**: All data goes through the self-hosted FastAPI backend
- **No realtime**: Slot updates use 30s polling (`SLOT_POLL_INTERVAL_MS`)
- **No Supabase Auth**: Custom JWT stored in `expo-secure-store`
- **Payment**: JazzCash/Easypaisa via `payment_url` redirect + polling to confirm.
  The gateway itself is still stubbed server-side — see the backend README.
- **QR offline**: JWT token cached in SecureStore at booking confirmation
- **Push**: an Expo push token is registered via `PATCH /users/me`; the backend
  sends booking/ground events through Expo. Tap-through routing lives in
  `src/utils/notificationRoutes.ts`.

## Signing in during development

The backend ships with `AUTH_BYPASS_OTP=true`, so any 6-digit code works. After
running its seeder (`docker compose exec api python -m app.seed`):

| Role | Phone |
|------|-------|
| Admin | `+923000000001` |
| Ground owner (Lahore) | `+923000000002` |
| Ground owner (Karachi) | `+923000000008` |
| Ground owner (Islamabad/Rawalpindi) | `+923000000009` |
| Manager (Lahore, two grounds) | `+923000000003` |
| Manager (Karachi) | `+923000000004` |
| Manager (Islamabad) | `+923000000010` |
| Manager (Rawalpindi) | `+923000000011` |
| Player (Lahore) | `+923000000005`, `+923000000006` |
| Player (Karachi) | `+923000000007` |
| Player (Islamabad) | `+923000000012` |
| Player (Rawalpindi) | `+923000000013` |
| Suspended player | `+923000000014` |

In development the app opens at the phone-entry screen on each cold start
(`EXPO_PUBLIC_PERSIST_AUTH_SESSION` defaults to off in dev), which makes switching
between seeded roles easy. Release builds remember the session; logout and account
deletion clear it.

## Builds (EAS)

`eas.json` has three profiles:

| Profile | What | API |
|---|---|---|
| `development` | Dev client (internal) | your `.env` |
| `preview` | Installable APK for testers | `https://staging-api.pitchpk.com/api/v1` |
| `production` | Play Store bundle / App Store build | `https://api.pitchpk.com/api/v1` |

Change the URLs in `eas.json` to your real domains.

One-time setup:

```bash
npm install -g eas-cli
eas login
eas init                       # creates the expo.dev project and prints its id
eas env:create --name EAS_PROJECT_ID --value <project-id> --environment production --environment preview --environment development
```

Builds:

```bash
eas build --profile preview --platform android      # APK to install and test
eas build --profile production --platform android   # .aab for the Play Store
eas build --profile production --platform ios       # needs an Apple Developer account
eas submit --profile production --platform android
```

EAS creates and stores the Android keystore on the first build. For iOS, EAS asks for
your Apple Developer account and manages certificates.

### Push notifications in builds

Expo Go isn't enough for push; store builds need:

1. **Android:** create a Firebase project (free), add an Android app with package
   `com.pitchpk.app`, download `google-services.json` and upload it as a file secret:
   `eas env:create --name GOOGLE_SERVICES_JSON --type file --value ./google-services.json`.
   Then upload the FCM V1 service-account key: `eas credentials` → Android →
   Google Service Account Key for Push Notifications.
2. **iOS:** `eas credentials` → iOS → Push Notifications key (EAS can create the APNs key).
3. Optional but recommended: turn on **Enhanced push security** in the Expo project and set
   the access token as `EXPO_ACCESS_TOKEN` on the backend, so only our server can send pushes.

### Google Maps (Android)

Create a **Maps SDK for Android** key in Google Cloud (free at this usage), restrict it to
package `com.pitchpk.app` plus the SHA-1 of the EAS signing key (`eas credentials` shows it),
and store it: `eas env:create --name GOOGLE_MAPS_API_KEY --value <key> --visibility sensitive`.
iOS uses Apple Maps and needs no key.

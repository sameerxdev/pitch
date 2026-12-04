const API_BASE_URL =
  process.env.EXPO_PUBLIC_API_BASE_URL ?? (__DEV__ ? "http://localhost:8000/api/v1" : "");

// Release builds must talk to the API over HTTPS: tokens, phone numbers and QR
// passes travel on every request. Fail at startup instead of leaking them.
if (!__DEV__ && !API_BASE_URL.startsWith("https://")) {
  throw new Error(
    "EXPO_PUBLIC_API_BASE_URL must be an https:// URL in release builds (set it in eas.json).",
  );
}

export const Config = {
  API_BASE_URL,
  QR_SCAN_WINDOW_MINUTES: 30,
  HOLD_DURATION_SECONDS: 600,
  OTP_RESEND_COOLDOWN_SECONDS: 30,
  OTP_MAX_ATTEMPTS: 3,
  MAX_REVIEW_PHOTOS: 3,
  MAX_GROUND_PHOTOS: 8,
  /** Players may only book slots within this many days from today. */
  PLAYER_MAX_BOOKING_DAYS_AHEAD: 14,
  SLOT_POLL_INTERVAL_MS: 30_000,
  PAYMENT_POLL_INTERVAL_MS: 3_000,
  PAYMENT_POLL_TIMEOUT_MS: 300_000,
  SESSION_TIMEOUT_DAYS: 30,
  /**
   * When true, the signed-in user is restored from SecureStore on launch (store
   * builds). When false, every cold start opens at phone entry, which is handy
   * while switching between seeded roles in development.
   * EXPO_PUBLIC_PERSIST_AUTH_SESSION overrides; default: off in dev, on in release.
   */
  PERSIST_AUTH_SESSION:
    (process.env.EXPO_PUBLIC_PERSIST_AUTH_SESSION ?? (__DEV__ ? "false" : "true")) === "true",
} as const;

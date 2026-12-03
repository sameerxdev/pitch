/**
 * Maps a push payload to the screen it should open.
 *
 * The server sends a semantic `type` plus ids (see the backend's
 * notification_service); routing is a client concern, so the translation lives
 * here. Only known types are routed: an arbitrary `route` in the payload is
 * ignored, so a crafted push can't deep-link anywhere in the app. Ids are
 * checked to be ObjectIds before they're put into a path.
 */
import type { UserRole } from "@/api/types";

type PushData = Record<string, unknown> | undefined;

function str(data: PushData, key: string): string | null {
  const value = data?.[key];
  return typeof value === "string" && value ? value : null;
}

const OBJECT_ID = /^[a-f0-9]{24}$/;

function id(data: PushData, key: string): string | null {
  const value = str(data, key);
  return value && OBJECT_ID.test(value) ? value : null;
}

export function routeForNotification(
  data: PushData,
  role: UserRole | undefined,
): string | null {
  const type = str(data, "type");
  const bookingId = id(data, "booking_id");

  switch (type) {
    case "booking_confirmed":
    case "booking_reminder":
      // The QR is the thing the player needs at the gate.
      return bookingId ? `/(player)/booking/${bookingId}/qr` : "/(player)/bookings";
    case "booking_completed":
      return bookingId
        ? `/(player)/booking/${bookingId}/review`
        : "/(player)/bookings";
    case "booking_cancelled":
      return role === "player" ? "/(player)/bookings" : "/(manager)/(tabs)/bookings";
    case "booking_created":
      // Only ground staff receive this one.
      return role === "manager"
        ? "/(manager)/(tabs)/bookings"
        : "/(owner)/(tabs)";
    case "manager_invite":
      // Invites are answered from the account screen.
      return role === "manager" ? "/(manager)/(tabs)/account" : "/(player)/profile";
    case "manager_assigned":
      return "/(manager)/ground-select";
    case "ground_status":
      return "/(owner)/(tabs)/grounds";
    case "review_reply":
      return "/(player)/bookings";
    default:
      return null;
  }
}

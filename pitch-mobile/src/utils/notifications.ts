import * as Notifications from "expo-notifications";
import Constants from "expo-constants";
import { Platform } from "react-native";
import { apiClient } from "@/api/client";

/** EAS project id: required for push tokens in standalone (store) builds. */
function easProjectId(): string | undefined {
  return (
    (Constants.expoConfig?.extra?.eas as { projectId?: string } | undefined)?.projectId ??
    Constants.easConfig?.projectId
  );
}

// expo-notifications remote push is not supported in Expo Go (SDK 53+).
// Guard every call so the app still boots in Expo Go without crashing.
try {
  Notifications.setNotificationHandler({
    handleNotification: async () => ({
      // Newer expo-notifications splits the old shouldShowAlert into:
      shouldShowBanner: true,
      shouldShowList: true,
      shouldPlaySound: true,
      shouldSetBadge: true,
    }),
  });
} catch {
  // Silently ignored in Expo Go
}

export async function registerForPushNotifications(): Promise<string | null> {
  try {
    const { status: existing } = await Notifications.getPermissionsAsync();
    let finalStatus = existing;

    if (existing !== "granted") {
      const { status } = await Notifications.requestPermissionsAsync();
      finalStatus = status;
    }

    if (finalStatus !== "granted") return null;

    if (Platform.OS === "android") {
      // Android 8+ shows nothing without a channel.
      await Notifications.setNotificationChannelAsync("default", {
        name: "Bookings",
        importance: Notifications.AndroidImportance.HIGH,
      });
    }

    const projectId = easProjectId();
    if (!projectId && !__DEV__) {
      console.warn("[push] No EAS projectId in the app config; set EAS_PROJECT_ID for builds.");
    }
    const token = (await Notifications.getExpoPushTokenAsync(projectId ? { projectId } : undefined)).data;
    await apiClient.patch("/users/me", { fcm_token: token });
    return token;
  } catch (err) {
    // Expected in Expo Go; anywhere else it means pushes won't arrive, so say so.
    console.warn("[push] Registration failed:", err instanceof Error ? err.message : err);
    return null;
  }
}

export function addNotificationListener(
  handler: (notification: Notifications.Notification) => void
): Notifications.Subscription | null {
  try {
    return Notifications.addNotificationReceivedListener(handler);
  } catch {
    return null;
  }
}

export function addNotificationResponseListener(
  handler: (response: Notifications.NotificationResponse) => void
): Notifications.Subscription | null {
  try {
    return Notifications.addNotificationResponseReceivedListener(handler);
  } catch {
    return null;
  }
}

export function removeSubscription(subscription: Notifications.Subscription | null): void {
  subscription?.remove();
}

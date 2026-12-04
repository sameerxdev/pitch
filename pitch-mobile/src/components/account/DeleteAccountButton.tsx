import React from "react";
import { Alert, TouchableOpacity, View } from "react-native";
import { Text } from "@/components/ui/Typography";
import { getApiErrorMessage } from "@/api/client";
import { useDeleteAccount } from "@/hooks/useAuth";
import { useAuthStore } from "@/stores/authStore";
import { colors } from "@/constants/colors";

const CONSEQUENCES: Record<string, string> = {
  player:
    "Your upcoming bookings will be cancelled and your name and number removed from your booking history and reviews.",
  manager: "You'll be removed from every ground you manage.",
  ground_owner:
    "Your grounds will be taken offline and their managers removed. This isn't possible while your grounds still have upcoming bookings.",
  admin: "You'll lose admin access.",
};

/**
 * In-app account deletion (required by the App Store and Play Store, sc-55).
 * Two confirmations, then the server deletes the account and the session is
 * cleared on this device; the root layout returns to the login screen.
 */
export function DeleteAccountButton() {
  const { user } = useAuthStore();
  const deleteAccount = useDeleteAccount();
  if (!user) return null;

  function confirmTwice() {
    Alert.alert(
      "Delete account?",
      `${CONSEQUENCES[user!.role] ?? ""}\n\nThis can't be undone. Signing in again with this number starts a new, empty account.`,
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Continue",
          style: "destructive",
          onPress: () =>
            Alert.alert("Delete permanently?", "Your account will be deleted now.", [
              { text: "Keep my account", style: "cancel" },
              {
                text: "Delete",
                style: "destructive",
                onPress: () =>
                  deleteAccount.mutate(undefined, {
                    onError: (err) => Alert.alert("Couldn't delete account", getApiErrorMessage(err)),
                  }),
              },
            ]),
        },
      ],
    );
  }

  return (
    <View style={{ alignItems: "center", marginTop: 8, marginBottom: 24 }}>
      <TouchableOpacity
        accessibilityRole="button"
        accessibilityLabel="Delete account"
        onPress={confirmTwice}
        disabled={deleteAccount.isPending}
        style={{ paddingVertical: 10, paddingHorizontal: 16 }}
      >
        <Text style={{ color: colors.danger, fontWeight: "600", fontSize: 14 }}>
          {deleteAccount.isPending ? "Deleting account…" : "Delete account"}
        </Text>
      </TouchableOpacity>
    </View>
  );
}

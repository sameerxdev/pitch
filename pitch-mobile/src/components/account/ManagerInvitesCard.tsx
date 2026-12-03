import React from "react";
import { Alert, View } from "react-native";
import { useRouter } from "expo-router";
import { Button } from "@/components/ui/Button";
import { Text } from "@/components/ui/Typography";
import { getApiErrorMessage } from "@/api/client";
import { useManagerInvites, useRespondToManagerInvite } from "@/hooks/useAuth";
import { useAuthStore } from "@/stores/authStore";
import { useManagerStore } from "@/stores/managerStore";
import { colors } from "@/constants/colors";
import type { ManagerAssignment } from "@/api/types";

/**
 * Invites from ground owners to manage their ground. Nothing changes for the
 * user until they accept here (sc-82).
 */
export function ManagerInvitesCard() {
  const { user } = useAuthStore();
  const router = useRouter();
  const enabled = user?.role === "player" || user?.role === "manager";
  const { data: invites } = useManagerInvites(enabled);
  const respond = useRespondToManagerInvite();

  if (!enabled || !invites || invites.length === 0) return null;

  function accept(invite: ManagerAssignment) {
    const becomingManager = user?.role === "player";
    Alert.alert(
      "Become a manager?",
      becomingManager
        ? `You'll manage ${invite.ground_name}. This number switches to a manager account, so you won't be able to book grounds as a player with it.`
        : `You'll also manage ${invite.ground_name}.`,
      [
        { text: "Not now", style: "cancel" },
        {
          text: "Accept",
          onPress: () =>
            respond.mutate(
              { id: invite.id, accept: true },
              {
                onSuccess: () => {
                  if (becomingManager) {
                    useManagerStore.getState().clearActiveGround();
                    router.replace("/(manager)/ground-select" as never);
                  }
                },
                onError: (err) => Alert.alert("Couldn't accept", getApiErrorMessage(err)),
              },
            ),
        },
      ],
    );
  }

  function decline(invite: ManagerAssignment) {
    Alert.alert("Decline invite?", `Decline the invite to manage ${invite.ground_name}?`, [
      { text: "Cancel", style: "cancel" },
      {
        text: "Decline",
        style: "destructive",
        onPress: () =>
          respond.mutate(
            { id: invite.id, accept: false },
            { onError: (err) => Alert.alert("Couldn't decline", getApiErrorMessage(err)) },
          ),
      },
    ]);
  }

  return (
    <View
      style={{
        backgroundColor: colors.surface,
        borderRadius: 20,
        padding: 20,
        marginBottom: 16,
      }}
    >
      <Text style={{ fontSize: 16, fontWeight: "800", color: colors.text, marginBottom: 4 }}>
        Manager invites
      </Text>
      <Text style={{ color: colors.textSecondary, fontSize: 13, marginBottom: 12 }}>
        A ground owner asked you to run check-ins and bookings for their ground.
      </Text>
      {invites.map((invite) => (
        <View
          key={invite.id}
          style={{ borderTopWidth: 1, borderTopColor: colors.border, paddingVertical: 12 }}
        >
          <Text style={{ fontWeight: "700", color: colors.text }}>{invite.ground_name}</Text>
          <Text style={{ color: colors.textSecondary, fontSize: 12, marginBottom: 10 }}>
            {[invite.ground_area, invite.ground_city].filter(Boolean).join(", ")}
          </Text>
          <View style={{ flexDirection: "row", gap: 8 }}>
            <View style={{ flex: 1 }}>
              <Button
                label="Accept"
                size="sm"
                fullWidth
                loading={respond.isPending && respond.variables?.id === invite.id && respond.variables.accept}
                onPress={() => accept(invite)}
              />
            </View>
            <View style={{ flex: 1 }}>
              <Button
                label="Decline"
                size="sm"
                variant="secondary"
                fullWidth
                disabled={respond.isPending}
                onPress={() => decline(invite)}
              />
            </View>
          </View>
        </View>
      ))}
    </View>
  );
}

import type { ConfigContext, ExpoConfig } from "expo/config";

/**
 * Extends app.json with values that must not be committed or that differ per
 * build. Set them as EAS environment variables / secrets (see README → Builds):
 *
 *   EAS_PROJECT_ID        expo.dev project id (`eas init` prints it)
 *   GOOGLE_MAPS_API_KEY   Maps SDK for Android key (restricted to com.pitchpk.app)
 *   GOOGLE_SERVICES_JSON  path to google-services.json (EAS "file" secret) for
 *                         Android push via FCM
 */
export default ({ config }: ConfigContext): ExpoConfig => {
  const projectId = process.env.EAS_PROJECT_ID;
  const mapsKey = process.env.GOOGLE_MAPS_API_KEY;
  const googleServicesFile = process.env.GOOGLE_SERVICES_JSON;

  return {
    ...config,
    name: config.name ?? "PITCH",
    slug: config.slug ?? "pitch-mobile",
    ...(projectId ? { owner: process.env.EXPO_OWNER ?? config.owner } : {}),
    android: {
      ...config.android,
      ...(googleServicesFile ? { googleServicesFile } : {}),
      config: {
        ...config.android?.config,
        ...(mapsKey ? { googleMaps: { apiKey: mapsKey } } : {}),
      },
    },
    extra: {
      ...config.extra,
      ...(projectId ? { eas: { projectId } } : {}),
    },
    ...(projectId
      ? { updates: { url: `https://u.expo.dev/${projectId}` }, runtimeVersion: { policy: "appVersion" } }
      : {}),
  };
};

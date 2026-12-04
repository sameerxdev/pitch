import axios, { AxiosError, InternalAxiosRequestConfig } from "axios";
import * as SecureStore from "expo-secure-store";
import { Config } from "@/constants/config";

if (__DEV__) {
  console.log("[api] base URL:", Config.API_BASE_URL);
}

export const apiClient = axios.create({
  baseURL: Config.API_BASE_URL,
  timeout: 15_000,
  headers: { "Content-Type": "application/json" },
});

interface RetryableRequest extends InternalAxiosRequestConfig {
  _retry?: boolean;
}

// Exactly these routes are called without an access token. Everything else,
// including /auth/logout, sends one.
const UNAUTHENTICATED_ROUTES = new Set(["/auth/request-otp", "/auth/verify-otp", "/auth/refresh"]);

function routePath(url: string | undefined): string {
  return (url ?? "").split("?")[0].replace(/\/+$/, "");
}

apiClient.interceptors.request.use(async (config) => {
  if (!UNAUTHENTICATED_ROUTES.has(routePath(config.url))) {
    const token = await SecureStore.getItemAsync("access_token");
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
  }
  return config;
});

// One refresh at a time: concurrent 401s all wait for the same rotation instead
// of each spending the (single-use) refresh token and logging the user out.
let refreshInFlight: Promise<string> | null = null;

async function refreshAccessToken(): Promise<string> {
  const refreshToken = await SecureStore.getItemAsync("refresh_token");
  if (!refreshToken) throw new Error("No refresh token");
  const { data: envelope } = await axios.post<{
    data: { access_token: string; refresh_token: string };
  }>(`${Config.API_BASE_URL}/auth/refresh`, { refresh_token: refreshToken });
  const { access_token, refresh_token } = envelope.data;
  await SecureStore.setItemAsync("access_token", access_token);
  await SecureStore.setItemAsync("refresh_token", refresh_token);
  return access_token;
}

apiClient.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const originalRequest = error.config as RetryableRequest | undefined;
    const path = routePath(originalRequest?.url);

    if (
      originalRequest &&
      error.response?.status === 401 &&
      !originalRequest._retry &&
      !UNAUTHENTICATED_ROUTES.has(path) &&
      path !== "/auth/logout"
    ) {
      originalRequest._retry = true;
      try {
        refreshInFlight ??= refreshAccessToken().finally(() => {
          refreshInFlight = null;
        });
        const accessToken = await refreshInFlight;
        originalRequest.headers.Authorization = `Bearer ${accessToken}`;
        return apiClient(originalRequest);
      } catch (refreshError) {
        // Only a definite "no" from the server ends the session. Network
        // errors, timeouts, 5xx and 429 (busy shared carrier IPs) keep the user
        // signed in; the request fails and can be retried.
        const status = axios.isAxiosError(refreshError) ? refreshError.response?.status : undefined;
        const noRefreshToken = refreshError instanceof Error && refreshError.message === "No refresh token";
        if (status === 401 || status === 403 || noRefreshToken) {
          const { useAuthStore } = await import("@/stores/authStore");
          await useAuthStore.getState().logout();
        }
      }
    }

    return Promise.reject(error);
  },
);

export function getApiErrorCode(error: unknown): string | null {
  if (axios.isAxiosError(error)) {
    return (
      (error.response?.data as { error?: { code?: string } })?.error?.code ??
      null
    );
  }
  return null;
}

export function getApiErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    if (error.code === "ECONNABORTED" || error.message.includes("timeout")) {
      return __DEV__
        ? "Cannot reach the server. Check Wi‑Fi and that EXPO_PUBLIC_API_BASE_URL matches your PC IP (see Metro QR URL)."
        : "The server is taking too long to respond. Check your connection and try again.";
    }
    if (error.message === "Network Error" || !error.response) {
      return __DEV__
        ? "Network error. Use the same Wi‑Fi as your dev machine and update the API URL in .env."
        : "No connection. Check your internet and try again.";
    }
    return (
      (error.response?.data as { error?: { message?: string } })?.error
        ?.message ?? error.message
    );
  }
  if (error instanceof Error) return error.message;
  return "An unexpected error occurred.";
}

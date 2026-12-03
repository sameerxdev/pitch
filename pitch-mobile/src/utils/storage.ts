import * as SecureStore from "expo-secure-store";
import type { CachedQR } from "@/api/types";

const QR_CACHE_PREFIX = "qr_cache_";
// SecureStore can't list keys, so remember which QR entries exist for logout.
const QR_CACHE_INDEX = "qr_cache_index";

async function readQrIndex(): Promise<string[]> {
  try {
    const raw = await SecureStore.getItemAsync(QR_CACHE_INDEX);
    return raw ? (JSON.parse(raw) as string[]) : [];
  } catch {
    return [];
  }
}

export async function cacheQR(bookingId: string, data: CachedQR): Promise<void> {
  await SecureStore.setItemAsync(
    `${QR_CACHE_PREFIX}${bookingId}`,
    JSON.stringify(data)
  );
  const index = await readQrIndex();
  if (!index.includes(bookingId)) {
    await SecureStore.setItemAsync(QR_CACHE_INDEX, JSON.stringify([...index, bookingId]));
  }
}

/** Removes every cached QR pass (called when the session ends). */
export async function clearCachedQRs(): Promise<void> {
  const index = await readQrIndex();
  await Promise.all(
    index.map((id) => SecureStore.deleteItemAsync(`${QR_CACHE_PREFIX}${id}`).catch(() => null)),
  );
  await SecureStore.deleteItemAsync(QR_CACHE_INDEX).catch(() => null);
}

export async function getCachedQR(bookingId: string): Promise<CachedQR | null> {
  try {
    const json = await SecureStore.getItemAsync(`${QR_CACHE_PREFIX}${bookingId}`);
    return json ? (JSON.parse(json) as CachedQR) : null;
  } catch {
    return null;
  }
}

export async function deleteCachedQR(bookingId: string): Promise<void> {
  await SecureStore.deleteItemAsync(`${QR_CACHE_PREFIX}${bookingId}`);
}

export async function setItem(key: string, value: string): Promise<void> {
  await SecureStore.setItemAsync(key, value);
}

export async function getItem(key: string): Promise<string | null> {
  return SecureStore.getItemAsync(key);
}

export async function removeItem(key: string): Promise<void> {
  await SecureStore.deleteItemAsync(key);
}

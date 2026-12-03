/**
 * Slot dates and hours are Pakistan time (UTC+5, no daylight saving), the same
 * convention the backend uses. Build instants from them explicitly so the
 * result doesn't depend on the device's time zone.
 */
const PKT_OFFSET = "+05:00";

/** Epoch ms of `hour` o'clock PKT on `slotDate` (YYYY-MM-DD; hour 24 = next midnight). */
export function slotStartMs(slotDate: string, hour: number): number {
  const base = Date.parse(`${slotDate}T00:00:00${PKT_OFFSET}`);
  return base + hour * 3_600_000;
}

/** True once the slot's start time has passed. */
export function hasSlotStarted(slotDate: string, startHour: number, now: number = Date.now()): boolean {
  return slotStartMs(slotDate, startHour) <= now;
}

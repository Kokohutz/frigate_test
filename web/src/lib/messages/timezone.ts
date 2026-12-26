import type { MessagesConfig, MessagesStatus } from "@/types/messages";

/** The time zone of this device. */
export function getOwnTimezone(): string {
  return new Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** Whether two names mean the same time zone, like "UTC" and "Etc/UTC". */
export function isSameTimezone(one: string, other: string): boolean {
  return getUsualName(one) === getUsualName(other);
}

/**
 * Get the time zone of this device if nobody has said which one the times are in, and
 * the server is somewhere else. Many of them think that they are in Greenwich.
 *
 * @param general The one that's set for all of Frigate
 */
export function getNewTimezone(
  { timezone }: MessagesConfig,
  status?: MessagesStatus,
  general?: string,
): string {
  const own = getOwnTimezone();
  const isKnown = timezone || general;
  return !isKnown && status && !isSameTimezone(status.timezone, own) ? own : "";
}

function getUsualName(timeZone: string): string {
  try {
    return new Intl.DateTimeFormat("en", { timeZone }).resolvedOptions()
      .timeZone;
  } catch {
    // the server may know some that this browser doesn't
    return timeZone;
  }
}

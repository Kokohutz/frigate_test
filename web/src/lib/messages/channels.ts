import type { ChannelSettings, MessengerChannel } from "@/types/messages";

export const PUBLIC_NTFY = "https://ntfy.sh";

/** What each messenger can't do without. */
const NEEDED: Record<MessengerChannel, string[]> = {
  telegram: ["bot_token", "chat_id"],
  discord: ["webhook_url"],
  slack: ["webhook_url"],
  ntfy: ["topic"],
  webhook: ["url"],
};

/** All the values that a messenger can have. */
const VALUES: Record<MessengerChannel, string[]> = {
  ...NEEDED,
  ntfy: ["url", "topic", "token"],
};

/** What somebody enters. An empty text is nothing. */
export type ChannelValues = Record<string, string>;

export function readSettings(settings?: object): ChannelValues {
  return Object.fromEntries(
    Object.entries(settings ?? {}).map(([key, value]) => [key, value ?? ""]),
  );
}

export function isComplete(
  channel: MessengerChannel,
  values: ChannelValues,
): boolean {
  return NEEDED[channel].every((key) => values[key]?.trim());
}

/** What's tried out. The server doesn't replace what's empty then. */
export function completeSettings(
  channel: MessengerChannel,
  values: ChannelValues,
): ChannelSettings {
  return channel === "ntfy"
    ? { ...values, url: values.url?.trim() || PUBLIC_NTFY }
    : values;
}

/** What's saved. The server knows what's usual, so that's left out. */
export function writeSettings(
  channel: MessengerChannel,
  values: ChannelValues,
): ChannelSettings {
  return Object.fromEntries(
    VALUES[channel].map((key) => {
      const value = values[key]?.trim();
      return [key, value && value !== PUBLIC_NTFY ? value : null];
    }),
  );
}

/** Everybody who knows the topic can read along, so nobody should guess it. */
export function makeTopic(): string {
  const letters = "abcdefghjkmnpqrstuvwxyz23456789";
  const random = crypto.getRandomValues(new Uint8Array(16));
  return `frigate-${[...random]
    .map((value) => letters[value % letters.length])
    .join("")}`;
}

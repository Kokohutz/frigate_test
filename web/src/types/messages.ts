/** Where messages can go. */
export const CHANNELS = [
  "push",
  "telegram",
  "discord",
  "slack",
  "ntfy",
  "webhook",
] as const;

export type Channel = (typeof CHANNELS)[number];

/** The ones that have settings. For push, each device registers itself. */
export type MessengerChannel = Exclude<Channel, "push">;

export const WEEKDAYS = [
  "monday",
  "tuesday",
  "wednesday",
  "thursday",
  "friday",
  "saturday",
  "sunday",
] as const;

export type Weekday = (typeof WEEKDAYS)[number];

/** What to tell people about. */
export type MessageRule = {
  name: string;
  enabled: boolean;
  /** Labels, empty for everything that's tracked. */
  objects: string[];
  /** What can be heard. Empty for a rule about what can be seen. */
  sounds: string[];
  /** People and number plates. */
  names: string[];
  /** Only people and vehicles that are nobody with a name. */
  strangers: boolean;
  /** Colors, types of vehicles, and animals: one of each group. */
  looks: string[];
  /** Empty for all of them. */
  cameras: string[];
  zones: string[];
  /** Two places as shares of the picture, like "0.1,0.5,0.9,0.5". */
  line: string;
  direction: "any" | "left" | "right";
  /** The corners in the same way. */
  area: string;
  /** For how long somebody has to stay, in seconds. */
  stays: number;
  only_unusual: boolean;
  /** Tell when nothing like that has happened instead. */
  nobody: boolean;
  /** Times of the day like "22:00", both empty for all day. */
  start: string;
  end: string;
  /** Empty for every day. */
  days: Weekday[];
  /** How long there's no other message about the same camera, in minutes. */
  pause: number;
  picture: boolean;
  channels: Channel[];
};

/** How to reach the messengers. Secrets that are saved come masked. */
export type ChannelsConfig = {
  telegram: { bot_token?: string | null; chat_id?: string | null };
  discord: { webhook_url?: string | null };
  slack: { webhook_url?: string | null };
  ntfy: { url: string; topic?: string | null; token?: string | null };
  webhook: { url?: string | null };
};

/** The settings of one of them. A value of null takes it away. */
export type ChannelSettings = Record<string, string | null>;

export type MessagesConfig = {
  rules: MessageRule[];
  problems: { enabled: boolean; channels: Channel[] };
  channels: ChannelsConfig;
  /** Where links in messages lead to, empty for no links. */
  address: string;
  timezone: string;
};

/** Why a message didn't get through. */
export type MessageTrouble =
  | "unreachable"
  | "untrusted"
  | "address"
  | "refused"
  | "broken"
  | "busy"
  | "missing"
  | "offline"
  | "late";

export type ChannelStatus = {
  /** Whether everything is set that it needs. */
  is_ready: boolean;
  /** Whether nothing is sent there, as local mode is on. */
  is_blocked: boolean;
  /** How many messages couldn't be sent yet. */
  waiting: number;
  problem: {
    /** In seconds since 1970. */
    since: number;
    trouble: MessageTrouble;
    /** What the service says about it. */
    detail: string;
    /** Whether somebody has to change something. */
    is_final: boolean;
  } | null;
  last_sent: number | null;
};

export type Delivery = {
  channel: Channel;
  /** It's suspended if nobody wanted to get anything about its camera this way. */
  state: "waiting" | "sent" | "failed" | "suspended";
  since: number;
  tried: number | null;
  trouble: MessageTrouble | null;
  detail: string;
};

export type SentMessage = {
  id: string;
  title: string;
  text: string;
  /** When it happened, in seconds since 1970. */
  time: number;
  /** "rule", "problem", "test" or what an assistant has sent. */
  kind: string;
  camera: string | null;
  /** Its path, empty if there's none. */
  picture: string;
  /** The page of the app that it's about, empty if there's none. */
  page: string;
  deliveries: Delivery[];
};

export type MessagesStatus = {
  channels: Record<Channel, ChannelStatus>;
  /** How many browsers have asked for messages. */
  devices: number;
  /** The newest one first. */
  messages: SentMessage[];
  is_paused: boolean;
  /** When they go on by themselves, null if they don't. */
  paused_until: number | null;
  /** The one that the times of the rules are in. */
  timezone: string;
};

/** What a rule would have told lately. */
export type RulePreview = {
  /** Since when everything is known, in seconds since 1970. */
  since: number;
  /** When the first object was saved, null if there's none. */
  known_since: number | null;
  days: {
    /** Like "2026-12-24". */
    date: string;
    /** How often it happened, or for "nobody" how many times ended. */
    found: number;
    messages: number;
  }[];
  count: number;
  /** The last ones, the newest one first. */
  messages: PreviewMessage[];
};

export type PreviewMessage = {
  time: number;
  /** The start of the time without anybody. */
  start?: number;
  id?: string;
  camera?: string;
  label?: string;
  name?: string | null;
  plate?: string | null;
  /** The way it's sent. */
  text?: string;
};

/** What came out when a channel was tried. */
export type TestAnswer =
  | { success: true }
  | { success: false; trouble: MessageTrouble; detail: string };

export type TelegramChat = { id: string; name: string };

export type ChatsAnswer =
  | {
      success: true;
      /** What it's called when somebody searches for it, without the @. */
      bot: string;
      chats: TelegramChat[];
    }
  | { success: false; trouble: MessageTrouble; detail: string };

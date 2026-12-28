/** What appears by itself in Home Assistant. */
export type HomeAssistantConfig = {
  enabled: boolean;
  /** Empty means all of them. */
  cameras: string[];
  /** After how many seconds somebody stays, instead of only passing by. */
  stays: number;
  pictures: boolean;
  picture_interval: number;
  /** Where Frigate is, for links. */
  address: string;
  discovery_prefix: string;
};

/** Paused means that local mode keeps Frigate away from the broker. */
export type BrokerState = "off" | "connecting" | "connected" | "paused";
export type BrokerProblem = "unreachable" | "login" | "refused";

/** Whether Home Assistant can hear Frigate, and what it knows. */
export type HomeAssistantStatus = {
  broker: { state: BrokerState; problem: BrokerProblem | null };
  devices: number;
  entities: number;
  /** When Home Assistant has last started, in seconds since 1970. */
  said_hello: number | null;
};

export type FoundBroker = { host: string; port: number; needs_login: boolean };

export type FoundHomeAssistant = {
  /** Their addresses. */
  home_assistants: string[];
  brokers: FoundBroker[];
  /** Where Frigate has looked. */
  networks: string[];
};

export type BrokerLogin = {
  host: string;
  port: number;
  user: string | null;
  password: string | null;
};

export type BrokerResult =
  | "fine"
  | "unreachable"
  | "silent"
  | "login"
  | "refused"
  | "offline";

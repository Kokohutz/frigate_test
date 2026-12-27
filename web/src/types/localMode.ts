/**
 * Where somebody is whom Frigate talks to. If nobody knows, that's treated like the
 * internet.
 */
export type Place = "home" | "internet" | "unknown";

/** Somebody whom Frigate talks to with the current settings. */
export type Connection = {
  kind: ConnectionKind;
  /** Whether local mode stops that, no matter if it's on right now. */
  is_blocked: boolean;
  /** The name of an AI provider, or of an account in a pool. */
  name: string | null;
  /** The pool of accounts that it's in. */
  pool: string | null;
  /** For those that can be anywhere. */
  place: Place | null;
  host: string | null;
};

export type ConnectionKind =
  | "detector"
  | "genai"
  | "plus"
  | "kaggle"
  | "modal"
  | "telegram"
  | "discord"
  | "slack"
  | "ntfy"
  | "webhook"
  | "mqtt"
  | "analytics"
  | "push"
  | "version_check";

/** What the server says about local mode. */
export type LocalModeStatus = {
  enabled: boolean;
  connections: Connection[];
};

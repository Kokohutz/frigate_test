import type { GenAIRole } from "@/types/frigateConfig";

export type Ability = "see" | "tools" | "embed" | "hear";

export type Known = {
  /** Null if nobody knows. */
  can: boolean | null;
  source: "test" | "server" | "provider" | "name" | "unknown";
};

export type AiProvider = {
  name: string;
  /** Who made it, like "openai". */
  provider: string;
  model: string;
  roles: GenAIRole[];
  /** Who looks at pictures for it. */
  pictures_by: string | null;
  /** Local mode doesn't allow to use it. */
  is_blocked: boolean;
  place: "home" | "internet" | "unknown";
  abilities: Record<Ability, Known>;
  /** Models of the same account that can do what this one can't. */
  other_models: Partial<Record<Ability, string[]>>;
};

export type AiProviders = {
  providers: AiProvider[];
  /** What Frigate can use from each kind of provider. */
  offers: Record<string, Ability[]>;
};

/** Something a provider should prove. */
export type Trial = {
  name: string;
  ability: Ability;
  pictures_by: string | null;
};

export type TrialResult = {
  works?: boolean;
  said?: string;
  detail?: string;
  seconds?: number;
  /** Why it couldn't be tried at all. */
  problem?: "unavailable" | "slow" | "failed";
};

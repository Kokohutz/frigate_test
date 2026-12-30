export const MODEL_SITES = ["huggingface", "kaggle", "roboflow"] as const;
export type ModelSite = (typeof MODEL_SITES)[number];

export type ModelFormat = "onnx" | "pytorch" | "transformers";

/** Something that a model knows. */
export type LibraryThing = {
  number: number;
  /** What its makers call it. */
  name: string;
  /** What it could be called here. */
  label: string;
};

export type LibraryModel = {
  id: string;
  title: string;
  source: ModelSite | "upload";
  source_id: string;
  url: string | null;
  license: string | null;
  file: string;
  is_converted: boolean;
  version: string;
  size: number;
  added_at: number;
  finds: LibraryThing[];
  /** Whether its file says what the things are. */
  is_named: boolean;
};

/** Why something didn't work: with the site, with the model, or here. */
export const MODEL_PROBLEMS = [
  "offline",
  "login",
  "refused",
  "missing",
  "busy",
  "too_large",
  "damaged",
  "broken",
  "split",
  "classifies",
  "other_task",
  "operators",
  "input",
  "output",
  "local_mode",
  "disk_full",
  "no_converter",
  "no_money",
  "conversion",
  "cancelled",
  "format",
  "unknown",
] as const;
export type ModelProblem = (typeof MODEL_PROBLEMS)[number];

export type ModelJob = {
  id: string;
  source: ModelSite | "upload";
  source_id: string;
  file: string;
  title: string;
  needs_conversion: boolean;
  step: "wait" | "download" | "convert" | "check" | "done" | "failed";
  done: number;
  total: number | null;
  problem: ModelProblem | null;
  detail: string;
  model: string | null;
};

export type ModelLibraryStatus = {
  models: LibraryModel[];
  jobs: ModelJob[];
  /** For each model in use, how many devices can run it right now. */
  helpers: Record<string, number>;
  converter_problem: ModelProblem | null;
  sites: Record<ModelSite, { has_login: boolean }>;
  is_blocked: boolean;
};

export type FoundModel = {
  hub: ModelSite;
  id: string;
  title: string;
  author: string;
  url: string;
  license: string | null;
  downloads: number | null;
  likes: number | null;
  formats: ModelFormat[];
  pictures: number | null;
};

export type ModelFile = {
  name: string;
  format: ModelFormat;
  size: number | null;
};

export type Refusal = {
  success: false;
  problem: ModelProblem;
  detail: string;
};

/** What the config says about a model in use. */
export type LibraryModelConfig = {
  enabled: boolean;
  things: { number: number; label: string }[];
  cameras: string[];
  min_score: number;
  alerts: boolean;
};

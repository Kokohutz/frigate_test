/** Who can do which job, and what to save so that they do it. */

import type { Ability, AiProvider, Trial } from "@/types/aiProviders";
import type { GenAIRole } from "@/types/frigateConfig";

export const JOBS = [
  "descriptions",
  "chat",
  "embeddings",
  "transcribe",
] as const satisfies readonly GenAIRole[];

export const ABILITIES = [
  "see",
  "tools",
  "embed",
  "hear",
] as const satisfies readonly Ability[];

type Needs = {
  /** What the provider has to do itself. */
  must: Ability | null;
  /** Whether there are pictures, which another provider can look at. */
  pictures: "needed" | "useful" | "none";
};

export const NEEDS: Record<GenAIRole, Needs> = {
  descriptions: { must: null, pictures: "needed" },
  chat: { must: "tools", pictures: "useful" },
  embeddings: { must: "embed", pictures: "needed" },
  transcribe: { must: "hear", pictures: "none" },
};

/** What Frigate uses for these two if no provider does it. */
export const BUILT_IN: Partial<Record<GenAIRole, string>> = {
  embeddings: "jinav1",
  transcribe: "whisper",
};

/** Somebody who can do a job, maybe with the help of another provider. */
export type Way = {
  id: string;
  provider: string;
  model: string;
  /** Who looks at the pictures for it. */
  picturesBy: string | null;
  /** Another model of the same account, which gets an entry of its own. */
  isNewModel: boolean;
  /** Whether all it needs is known to work. */
  isSure: boolean;
};

export type Unable = {
  provider: string;
  model: string;
  lacks: Ability | "write";
};

export type Choices = {
  /** They only need themselves. */
  alone: Way[];
  /** Another provider looks at the pictures for them. */
  helped: Way[];
  /** Other models that the providers have, too. */
  newModels: Way[];
  unable: Unable[];
};

const wayOf = (
  { name, model }: AiProvider,
  picturesBy: string | null,
  isSure: boolean,
): Way => ({
  id: picturesBy ? `${name}+${picturesBy}` : name,
  provider: name,
  model,
  picturesBy,
  isNewModel: false,
  isSure,
});

/** Whether a model is made for the search or for speech, and can't answer. */
export const isMute = ({
  abilities: { see, tools, embed, hear },
}: AiProvider) =>
  (embed.can === true || hear.can === true) &&
  see.can === false &&
  tools.can === false;

/** Find everybody who can do a job. */
export function findChoices(job: GenAIRole, all: AiProvider[]): Choices {
  const { must, pictures } = NEEDS[job];
  const providers = all.filter(({ is_blocked }) => !is_blocked);
  const helping = new Set(all.map(({ pictures_by }) => pictures_by));
  const eyes = providers.filter(
    ({ abilities, pictures_by }) =>
      abilities.see.can !== false &&
      // models for the search only compare pictures, they can't describe them
      abilities.embed.can !== true &&
      !pictures_by,
  );
  const choices: Choices = { alone: [], helped: [], newModels: [], unable: [] };

  for (const provider of providers) {
    const { name, abilities, place } = provider;
    const lacks = (ability: Ability) => abilities[ability].can === false;
    const isSure = (ability: Ability) => abilities[ability].can === true;

    const wanted: Ability | null = must && lacks(must) ? must : null;

    if (wanted ?? (pictures === "needed" && lacks("see"))) {
      for (const model of provider.other_models[wanted ?? "see"] ?? []) {
        choices.newModels.push({
          id: `${name}:${model}`,
          provider: name,
          model,
          picturesBy: null,
          isNewModel: true,
          isSure: true,
        });
      }
    }

    if (wanted) {
      choices.unable.push({
        provider: name,
        model: provider.model,
        lacks: wanted,
      });
      continue;
    }

    if (job === "descriptions" && isMute(provider)) {
      choices.unable.push({
        provider: name,
        model: provider.model,
        lacks: "write",
      });
      continue;
    }

    const isMustSure = !must || isSure(must);
    const isHelper = helping.has(name);
    // whoever looks for others can't have somebody look for it
    const helpers = isHelper ? [] : eyes.filter((other) => other !== provider);

    // the help counts for all its jobs, so another one would lose it
    const isHelpNeeded =
      !!provider.pictures_by &&
      pictures !== "none" &&
      provider.roles.some(
        (role) => role !== job && NEEDS[role].pictures === "needed",
      );

    if (isHelpNeeded) {
      // it's only offered together with somebody who looks at pictures
    } else if (pictures !== "needed" || !lacks("see")) {
      choices.alone.push(
        wayOf(
          provider,
          null,
          isMustSure && (pictures !== "needed" || isSure("see")),
        ),
      );
    } else if (!helpers.length) {
      choices.unable.push({
        provider: name,
        model: provider.model,
        lacks: "see",
      });
    }

    if (pictures === "none") {
      continue;
    }

    for (const helper of helpers) {
      // whoever sees only needs help if that keeps the pictures at home
      const keepsHome = place === "internet" && helper.place === "home";

      if (lacks("see") || keepsHome || provider.pictures_by === helper.name) {
        choices.helped.push(
          wayOf(
            provider,
            helper.name,
            isMustSure && helper.abilities.see.can === true,
          ),
        );
      }
    }
  }

  return choices;
}

type Settings = {
  semantic_search?: { model?: string | null };
  audio_transcription?: { model?: string | null };
};

/** The setting that says whether a provider or Frigate itself does the job. */
const MODEL_OF = {
  embeddings: "semantic_search",
  transcribe: "audio_transcription",
} as const;

const hasModel = (job: GenAIRole): job is keyof typeof MODEL_OF =>
  job in MODEL_OF;

/** Who does a job right now. */
export function findCurrent(
  job: GenAIRole,
  providers: AiProvider[],
  settings: Settings,
): Way | "server" | null {
  if (hasModel(job)) {
    const model = settings[MODEL_OF[job]]?.model;

    if (!providers.some(({ name }) => name === model)) {
      return "server";
    }
  }

  const provider = providers.find(({ roles }) => roles.includes(job));

  if (!provider) {
    return null;
  }

  const picturesBy =
    NEEDS[job].pictures === "none" ? null : provider.pictures_by;
  return wayOf(provider, picturesBy, false);
}

type Entry = {
  roles?: GenAIRole[];
  pictures_by?: string | null;
  copy_of?: string;
  model?: string;
};

export type AiProvidersChange = {
  genai: Record<string, Entry>;
  semantic_search?: { model: string };
  audio_transcription?: { model: string };
};

export type Plan = {
  change: AiProvidersChange;
  /** Who does it afterwards, null if that's nobody or Frigate itself. */
  name: string | null;
  needsRestart: boolean;
  /** What the search has saved so far doesn't fit to the new model. */
  needsNewIndex: boolean;
};

/** Find a name for another model of a provider. */
function nameFor(way: Way, job: GenAIRole, providers: AiProvider[]): string {
  const base = `${way.provider}-${job}`;
  const taken = new Set(providers.map(({ name }) => name));
  let name = base;

  for (let number = 2; taken.has(name); number++) {
    name = `${base}-${number}`;
  }

  return name;
}

/** Find out what to save so that somebody else does a job. */
export function planFor(
  job: GenAIRole,
  way: Way | "server" | null,
  providers: AiProvider[],
  settings: Settings,
): Plan {
  const genai: Record<string, Entry> = {};
  const chosen = way === "server" ? null : way;
  const name = chosen
    ? chosen.isNewModel
      ? nameFor(chosen, job, providers)
      : chosen.provider
    : null;

  // each job has one provider at most
  for (const { name: other, roles } of providers) {
    if (other !== name && roles.includes(job)) {
      genai[other] = { roles: roles.filter((role) => role !== job) };
    }
  }

  if (chosen && name) {
    const provider = providers.find(({ name: other }) => other === name);
    const roles = provider?.roles ?? [];
    genai[name] = {
      ...(chosen.isNewModel && {
        copy_of: chosen.provider,
        model: chosen.model,
      }),
      ...(!roles.includes(job) && { roles: [...roles, job] }),
      ...(NEEDS[job].pictures !== "none" &&
        chosen.picturesBy !== (provider?.pictures_by ?? null) && {
          pictures_by: chosen.picturesBy,
        }),
    };
  }

  const change: AiProvidersChange = { genai };
  let needsRestart = false;

  if (hasModel(job) && way !== null) {
    const section = MODEL_OF[job];
    const model = name ?? BUILT_IN[job]!;

    if (settings[section]?.model !== model) {
      change[section] = { model };
      needsRestart = true;
    }
  }

  return {
    change,
    name,
    needsRestart,
    needsNewIndex: job === "embeddings" && way !== null,
  };
}

/** What somebody has to prove before a job is in good hands. */
export function examsFor(
  job: GenAIRole,
  name: string,
  picturesBy: string | null,
  sees: boolean | null,
): Trial[] {
  const { must, pictures } = NEEDS[job];
  const trials: Trial[] = [];

  if (must) {
    trials.push({ name, ability: must, pictures_by: null });
  }

  if (pictures === "needed" || (pictures === "useful" && sees !== false)) {
    trials.push({ name, ability: "see", pictures_by: picturesBy });
  }

  return trials;
}

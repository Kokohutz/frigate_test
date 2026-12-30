import { useCallback, useState } from "react";
import axios from "axios";
import useSWR from "swr";
import {
  type AiProvidersChange,
  examsFor,
  planFor,
  type Way,
} from "@/lib/ai-providers/plan";
import type { AiProviders, Trial, TrialResult } from "@/types/aiProviders";
import type { FrigateConfig, GenAIRole } from "@/types/frigateConfig";

const keyOf = ({ name, ability, pictures_by }: Trial) =>
  [name, ability, pictures_by ?? ""].join("|");

const messageOf = (error: unknown) =>
  (axios.isAxiosError(error) && error.response?.data?.message) ||
  (error instanceof Error ? error.message : String(error));

export type SavedJob = {
  undo: () => void;
  needsRestart: boolean;
  needsNewIndex: boolean;
};

/** Who writes, chats, searches and listens, what they can do, and tests of that. */
export function useAiProviders(
  onSaved: (saved: SavedJob) => void,
  onError: (message: string) => void,
) {
  const { data: config, mutate: mutateConfig } =
    useSWR<FrigateConfig>("config");
  const {
    data,
    error,
    mutate: mutateAbilities,
  } = useSWR<AiProviders>("genai/abilities", { revalidateOnFocus: false });
  // null while a test runs
  const [results, setResults] = useState<Record<string, TrialResult | null>>(
    {},
  );
  const [saving, setSaving] = useState<GenAIRole | null>(null);

  const refresh = useCallback(
    () => Promise.all([mutateConfig(), mutateAbilities()]),
    [mutateConfig, mutateAbilities],
  );

  const run = useCallback(
    async (trials: Trial[]) => {
      const put = (trial: Trial, result: TrialResult | null) =>
        setResults((results) => ({ ...results, [keyOf(trial)]: result }));

      trials.forEach((trial) => put(trial, null));

      // one after the other, as a small server has only room for one question
      for (const trial of trials) {
        try {
          const { data } = await axios.post<TrialResult>("genai/trial", trial);
          put(trial, data);
        } catch {
          put(trial, { problem: "failed" });
        }
      }

      await mutateAbilities();
    },
    [mutateAbilities],
  );

  const write = useCallback(
    async (config_data: AiProvidersChange, needsRestart: boolean) => {
      const { data } = await axios.put<{ undo: AiProvidersChange }>(
        "config/set",
        {
          requires_restart: needsRestart ? 1 : 0,
          update_topic: "config/genai",
          config_data,
          undoable: true,
        },
      );
      await refresh();
      return data.undo;
    },
    [refresh],
  );

  /** Give a job to somebody else, who has to prove at once that they can do it. */
  const assign = useCallback(
    async (job: GenAIRole, way: Way | "server" | null) => {
      if (!config || !data) {
        return;
      }

      const plan = planFor(job, way, data.providers, config);
      setSaving(job);

      try {
        const undo = await write(plan.change, plan.needsRestart);
        onSaved({
          undo: () => {
            write(undo, plan.needsRestart).catch((error) =>
              onError(messageOf(error)),
            );
          },
          needsRestart: plan.needsRestart,
          needsNewIndex: plan.needsNewIndex,
        });
      } catch (error) {
        onError(messageOf(error));
        return;
      } finally {
        setSaving(null);
      }

      if (plan.name && way && way !== "server") {
        const provider = data.providers.find(({ name }) => name === plan.name);
        const sees = way.picturesBy ? true : provider?.abilities.see.can;
        void run(examsFor(job, plan.name, way.picturesBy, sees ?? null));
      }
    },
    [config, data, write, run, onSaved, onError],
  );

  return {
    config,
    providers: data?.providers,
    offers: data?.offers,
    hasFailed: !!error && !data,
    reload: mutateAbilities,
    /** Undefined if there was no test, and null while it runs. */
    resultOf: (trial: Trial) => results[keyOf(trial)],
    run,
    saving,
    assign,
  };
}

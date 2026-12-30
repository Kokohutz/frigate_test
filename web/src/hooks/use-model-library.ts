import axios from "axios";
import { useCallback, useMemo, useState } from "react";
import useSWR from "swr";
import type { FrigateConfig } from "@/types/frigateConfig";
import type {
  FoundModel,
  LibraryModelConfig,
  ModelJob,
  ModelLibraryStatus,
  ModelProblem,
  ModelSite,
  Refusal,
} from "@/types/modelLibrary";

const BUSY_INTERVAL = 700;
const QUIET_INTERVAL = 10_000;

/** The parts of cameras that have to hear about what a model finds. */
const UPDATE_TOPICS = ["config/cameras/*/objects", "config/cameras/*/review"];

/** Where the login for each site is in the config. */
const toLoginChange = (site: ModelSite, login: string) =>
  site === "kaggle"
    ? { second_look: { kaggle: { token: login } } }
    : {
        model_library: {
          [site === "roboflow" ? "roboflow_key" : "huggingface_token"]: login,
        },
      };

export const isOver = ({ step }: ModelJob) =>
  step === "done" || step === "failed";

type Notify = {
  onSaved: (undo: () => void) => void;
  onError: (message: string) => void;
};

/** The models from the internet, and what to do with them. */
export function useModelLibrary({ onSaved, onError }: Notify) {
  const { data: config, mutate: mutateConfig } = useSWR<FrigateConfig>(
    "config",
    { revalidateOnFocus: false },
  );
  const { data, error, mutate } = useSWR<ModelLibraryStatus>("model_library", {
    refreshInterval: (status) =>
      status?.jobs.some((job) => !isOver(job)) ? BUSY_INTERVAL : QUIET_INTERVAL,
  });
  /** How much of a file is sent to the server, null while there's none. */
  const [sent, setSent] = useState<{ name: string; share: number } | null>(
    null,
  );

  const known = useMemo(
    () =>
      new Set(
        config?.models.flatMap(
          ({ labelmap }) => Object.values(labelmap) as string[],
        ),
      ),
    [config],
  );

  /** Why it didn't work, null if it did. */
  const ask = useCallback(
    async (
      request: () => Promise<{ data: { success: true } | Refusal }>,
    ): Promise<ModelProblem | null> => {
      try {
        const { data } = await request();
        await mutate();
        return data.success ? null : data.problem;
      } catch (error) {
        return axios.isAxiosError(error) && error.response?.status === 413
          ? "too_large"
          : "unknown";
      }
    },
    [mutate],
  );

  const download = useCallback(
    ({ hub, id }: Pick<FoundModel, "hub" | "id">, file: string) =>
      ask(() => axios.post("model_library/download", { hub, id, file })),
    [ask],
  );

  const upload = useCallback(
    async (file: File) => {
      const body = new FormData();
      body.append("file", file);
      setSent({ name: file.name, share: 0 });

      try {
        return await ask(() =>
          axios.post("model_library/upload", body, {
            onUploadProgress: ({ progress }) =>
              setSent({ name: file.name, share: progress ?? 0 }),
          }),
        );
      } finally {
        setSent(null);
      }
    },
    [ask],
  );

  /** Stop a job, or forget about one that is over. */
  const cancel = useCallback(
    async (job: string) => {
      await axios.delete(`model_library/jobs/${job}`).catch(() => undefined);
      await mutate();
    },
    [mutate],
  );

  const write = useCallback(
    async (
      config_data: Record<string, unknown>,
      update_topics = UPDATE_TOPICS,
    ) => {
      const { data } = await axios.put<{ undo: Record<string, unknown> }>(
        "config/set",
        {
          requires_restart: 0,
          config_data,
          update_topics,
          undoable: true,
        },
      );
      await Promise.all([mutateConfig(), mutate()]);
      return data.undo;
    },
    [mutateConfig, mutate],
  );

  const save = useCallback(
    async (...change: Parameters<typeof write>): Promise<boolean> => {
      try {
        const undo = await write(...change);
        onSaved(() => {
          write(undo).catch((error) => onError(messageOf(error)));
        });
        return true;
      } catch (error) {
        onError(messageOf(error));
        return false;
      }
    },
    [write, onSaved, onError],
  );

  /** Let a model look, or change how it does that. */
  const use = useCallback(
    (id: string, model: LibraryModelConfig) =>
      save({ model_library: { models: { [id]: model } } }),
    [save],
  );

  const turn = useCallback(
    (id: string, enabled: boolean) =>
      save({ model_library: { models: { [id]: { enabled } } } }),
    [save],
  );

  const remove = useCallback(
    async (id: string) => {
      try {
        if (config?.model_library?.models[id]) {
          await write({ model_library: { models: { [id]: null } } });
        }

        await axios.delete(`model_library/${id}`);
        await mutate();
        return true;
      } catch (error) {
        onError(messageOf(error));
        return false;
      }
    },
    [config, write, mutate, onError],
  );

  const saveLogin = useCallback(
    async (site: ModelSite, login: string) => {
      try {
        await write(toLoginChange(site, login), []);
        return true;
      } catch (error) {
        onError(messageOf(error));
        return false;
      }
    },
    [write, onError],
  );

  return {
    config,
    known,
    status: data,
    hasFailed: !data && !!error,
    reload: mutate,
    sent,
    download,
    upload,
    cancel,
    use,
    turn,
    remove,
    saveLogin,
  };
}

function messageOf(error: unknown): string {
  return axios.isAxiosError<{ message?: string }>(error)
    ? (error.response?.data?.message ?? error.message)
    : String(error);
}

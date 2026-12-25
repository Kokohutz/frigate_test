import axios from "axios";
import { useCallback, useContext, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import { Button } from "@/components/ui/button";
import { StatusBarMessagesContext } from "@/context/statusbar-context";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { Saving, SavingDone } from "@/types/tuneUp";

export type TuneUpActions = {
  /** What something is being done about at the moment, by its id. */
  busy: string[];
  apply: (savings: Saving[]) => Promise<void>;
  undo: (change: SavingDone) => Promise<void>;
  findStream: (savings: Saving[]) => Promise<void>;
  setHidden: (saving: Saving, isHidden: boolean) => Promise<void>;
};

/**
 * What can be done about the CPU time that cameras take.
 *
 * @param onRestart Asks whether to restart Frigate
 */
export function useTuneUpActions(onRestart: () => void): TuneUpActions {
  const { t } = useTranslation([
    "views/system",
    "views/settings",
    "components/dialog",
    "common",
  ]);
  const { mutate } = useSWRConfig();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const statusBar = useContext(StatusBarMessagesContext);
  const [busy, setBusy] = useState<string[]>([]);

  /** Does one thing after the other, and shows what has become of it. */
  const run = useCallback(
    async (ids: string[], request: (id: string) => Promise<unknown>) => {
      setBusy((busy) => [...busy, ...ids]);

      try {
        for (const id of ids) {
          await request(id);
        }

        return true;
      } catch (error) {
        const message =
          (axios.isAxiosError(error) && error.response?.data?.message) ||
          (error instanceof Error ? error.message : String(error));
        toast.error(
          t("toast.save.error.title", { ns: "common", errorMessage: message }),
        );
        return false;
      } finally {
        await Promise.all([mutate("tune_up"), mutate("config")]);
        setBusy((busy) => busy.filter((id) => !ids.includes(id)));
      }
    },
    [mutate, t],
  );

  const announceRestart = useCallback(() => {
    statusBar?.addMessage(
      "config_restart_required",
      t("configForm.restartRequiredFooter", { ns: "views/settings" }),
      undefined,
      "config_restart_required",
    );
    toast.success(t("toast.successRestartRequired", { ns: "views/settings" }), {
      duration: 10_000,
      action: (
        <Button size="sm" className="ml-auto shrink-0" onClick={onRestart}>
          {t("restart.button", { ns: "components/dialog" })}
        </Button>
      ),
    });
  }, [onRestart, statusBar, t]);

  const apply = useCallback(
    async (savings: Saving[]) => {
      const isDone = await run(
        savings.map(({ id }) => id),
        (id) => axios.post("tune_up/apply", { id }),
      );

      if (!isDone) {
        return;
      }

      if (savings.some(({ needs_restart }) => needs_restart)) {
        announceRestart();
      } else {
        toast.success(t("tuneUp.toast.applied"));
      }
    },
    [run, announceRestart, t],
  );

  const undo = useCallback(
    async (change: SavingDone) => {
      const isDone = await run([change.id], (id) =>
        axios.post("tune_up/undo", { id }),
      );

      if (!isDone) {
        return;
      }

      // what never took effect doesn't have to be taken back with a restart
      if (change.needs_restart && !change.is_pending) {
        announceRestart();
      } else {
        toast.success(t("tuneUp.toast.undone"));
      }
    },
    [run, announceRestart, t],
  );

  const findStream = useCallback(
    async (savings: Saving[]) => {
      setBusy((busy) => [...busy, ...savings.map(({ id }) => id)]);

      // one camera that's off says nothing about the others
      for (const { id, camera } of savings) {
        try {
          await axios.post("tune_up/find_stream", { camera });
          await mutate("tune_up");
        } catch {
          toast.error(
            t("tuneUp.toast.noAnswer", {
              camera: resolveCameraName(config, camera ?? undefined),
            }),
          );
        } finally {
          setBusy((busy) => busy.filter((other) => other !== id));
        }
      }
    },
    [config, mutate, t],
  );

  const setHidden = useCallback(
    async ({ id }: Saving, isHidden: boolean) => {
      await run([id], (id) =>
        axios.put("tune_up/hidden", { id, is_hidden: isHidden }),
      );
    },
    [run],
  );

  return { busy, apply, undo, findStream, setHidden };
}

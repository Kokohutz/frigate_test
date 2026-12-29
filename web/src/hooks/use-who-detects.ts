import axios from "axios";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { useModal } from "@/hooks/use-modal";
import type { Box } from "@/lib/browser-detection/boxes";
import { type Source, SOURCES, USUAL_ORDER } from "@/lib/who-detects/plan";
import type { ServerTrial } from "@/lib/who-detects/results";
import { type DeviceTrial, tryDevice } from "@/lib/who-detects/trial";
import type { FrigateConfig } from "@/types/frigateConfig";

export type WhoDetects = {
  order: Source[];
  people: Box[];
  server: {
    is_on: boolean;
    /** The same after a restart. */
    will_be_on: boolean;
    cores: number;
    /** Instructions that its processor lacks. */
    missing: string[];
    trial: ServerTrial | null;
  };
  modal: { trial: ServerTrial | null };
};

export type DeviceState =
  | { status: "running" }
  | { status: "done"; trial: DeviceTrial }
  | { status: "failed" };

export type WhoDetectsChange = {
  browser_detection?: Record<string, unknown>;
  modal?: Record<string, unknown>;
  smooth_video?: Record<string, unknown>;
};

const BUSY_INTERVAL = 500;
const QUIET_INTERVAL = 15_000;

export const isOver = (trial: ServerTrial | null) =>
  !trial || trial.state === "done" || trial.state === "failed";

/** Who can find objects, how they do in a test, and how to change that. */
export function useWhoDetects(
  onChanged: (undo: () => void) => void,
  onError: (message: string) => void,
) {
  const { data: config, mutate: mutateConfig } = useSWR<FrigateConfig>(
    "config",
    { revalidateOnFocus: false },
  );
  const {
    data: who,
    error,
    mutate: mutateWho,
  } = useSWR<WhoDetects>("browser_detection/who", {
    refreshInterval: (who) =>
      who && !(isOver(who.server.trial) && isOver(who.modal.trial))
        ? BUSY_INTERVAL
        : QUIET_INTERVAL,
  });
  const { data: modal, mutate: mutateModal } = useModal();
  // the order is shown at once, and saved after that
  const [moved, setMoved] = useState<Source[] | null>(null);
  const [device, setDevice] = useState<DeviceState | null>(null);
  const run = useRef<AbortController | null>(null);

  useEffect(() => () => run.current?.abort(), []);

  const works = config?.browser_detection;
  const on = useMemo<Record<Source, boolean>>(
    () => ({
      device: Boolean(works?.enabled && works.save),
      modal: Boolean(config?.modal?.enabled && config.modal.live),
      server: who?.server.will_be_on ?? true,
    }),
    [works, config, who],
  );

  const test = useCallback(
    async (source: Source) => {
      if (source !== "device") {
        try {
          await axios.post(`browser_detection/test/${source}`);
          await mutateWho();
        } catch (error) {
          onError(messageOf(error));
        }
        return;
      }

      run.current?.abort();
      const controller = new AbortController();
      run.current = controller;
      setDevice({ status: "running" });

      try {
        const trial = await tryDevice(controller.signal);
        setDevice({ status: "done", trial });
      } catch {
        if (run.current === controller) {
          setDevice({ status: "failed" });
        }
      }
    },
    [mutateWho, onError],
  );

  const refresh = useCallback(
    () => Promise.all([mutateConfig(), mutateWho(), mutateModal()]),
    [mutateConfig, mutateWho, mutateModal],
  );

  const write = useCallback(
    async (
      config_data: WhoDetectsChange,
      needsRestart: boolean,
      onWritten?: () => Promise<void>,
    ) => {
      const { data } = await axios.put<{ undo: WhoDetectsChange }>(
        "config/set",
        {
          requires_restart: needsRestart ? 1 : 0,
          config_data,
          undoable: true,
        },
      );
      await onWritten?.();
      await refresh();
      return data.undo;
    },
    [refresh],
  );

  /**
   * Save something, and offer to take it back.
   *
   * @param onWritten Called before the page shows the change
   */
  const save = useCallback(
    async (
      config_data: WhoDetectsChange,
      needsRestart = false,
      onWritten?: () => Promise<void>,
    ) => {
      try {
        const undo = await write(config_data, needsRestart, onWritten);
        onChanged(() => {
          write(undo, needsRestart).catch((error) => onError(messageOf(error)));
        });
        return true;
      } catch (error) {
        onError(messageOf(error));
        return false;
      }
    },
    [write, onChanged, onError],
  );

  const turn = useCallback(
    async (source: Source, isOn: boolean) => {
      const hasWorked = await save(
        source === "device"
          ? {
              browser_detection: isOn
                ? { enabled: true, save: true }
                : { enabled: false },
            }
          : source === "modal"
            ? {
                modal: isOn
                  ? { enabled: true, live: true }
                  : { enabled: false },
              }
            : { browser_detection: { on_server: isOn } },
        source === "server",
        // a former result shouldn't show up again
        isOn ? () => test(source) : undefined,
      );

      if (hasWorked && !isOn && source === "device") {
        run.current?.abort();
        run.current = null;
        setDevice(null);
      }
    },
    [save, test],
  );

  const move = useCallback(
    async (order: Source[]) => {
      setMoved(order);
      const hasWorked = await save({ browser_detection: { order } });
      setMoved(null);

      // another order means that others have to prove themselves
      if (hasWorked) {
        SOURCES.filter((source) => on[source]).forEach(
          (source) => void test(source),
        );
      }
    },
    [on, save, test],
  );

  return {
    config,
    who,
    modal,
    hasFailed: !who && !!error,
    reload: refresh,
    order: moved ?? who?.order ?? [...USUAL_ORDER],
    on,
    device,
    test,
    turn,
    move,
    save,
  };
}

function messageOf(error: unknown): string {
  return axios.isAxiosError<{ message?: string }>(error)
    ? (error.response?.data?.message ?? error.message)
    : String(error);
}

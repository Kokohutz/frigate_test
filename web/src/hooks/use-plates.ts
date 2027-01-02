import { useCallback, useMemo, useSyncExternalStore } from "react";
import axios, { isAxiosError } from "axios";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";
import { toast } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import useSWRInfinite from "swr/infinite";
import { useHelpObstacle } from "@/hooks/use-help-obstacle";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useServerHelp } from "@/hooks/use-server-help";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { labelOptions, knownLabels } from "@/lib/builder/blocks";
import type { SavedSettings } from "@/lib/builder/cards";
import { changeLook, topicsOf } from "@/lib/builder/changes";
import { isForPeople } from "@/lib/people";
import { plateWork } from "@/lib/plate-recognition/plateWork";
import { hasPlate, looksForVehicles } from "@/lib/plates";
import type { FrigateConfig } from "@/types/frigateConfig";
import type {
  KnownPlate,
  PlateSighting,
  PlatesState,
  RegularPlate,
} from "@/types/plates";
import { isReplayCamera } from "@/utils/cameraUtil";

/** How often to ask how far it is, in milliseconds. */
const BUSY_INTERVAL = 5000;
const QUIET_INTERVAL = 30_000;

/** How many to ask for at once. */
const PAGE = 60;

/** Everything that changes with what a plate says, or with whose it is. */
const PLATES = /^(plates\/(sightings|known|regulars)|names|names\/sightings)$/;

/** How far reading plates has got. For admins only. */
export function usePlatesState(): PlatesState | null | undefined {
  const isAdmin = useIsAdmin();
  const { data, error } = useSWR<PlatesState>(isAdmin ? "plates" : null, {
    refreshInterval: (state) =>
      state?.enabled && state.waiting > 0 ? BUSY_INTERVAL : QUIET_INTERVAL,
  });
  return isAdmin ? (data ?? (error ? null : undefined)) : null;
}

/**
 * Vehicles on whose plates something could be read, the latest first.
 *
 * @param search - Only plates that contain this
 * @param isUnsure - Only those that somebody should have a look at
 * @param isPaused - Whether everything has to stay as it is, as somebody is busy with it
 */
export function usePlateSightings(
  search: string,
  isUnsure: boolean,
  isPaused: boolean,
) {
  const query = { search, unsure: isUnsure, limit: PAGE };
  const { data, error, isLoading, size, setSize, mutate } = useSWRInfinite<
    PlateSighting[]
  >(
    (index, last: PlateSighting[] | null) => {
      if (index === 0) {
        return ["plates/sightings", query];
      }

      return last?.length === PAGE
        ? ["plates/sightings", { ...query, before: last.at(-1)!.start_time }]
        : null;
    },
    {
      // nothing should move any more once somebody has scrolled down
      refreshInterval: (pages) =>
        isPaused || (pages?.length ?? 0) > 1 ? 0 : QUIET_INTERVAL,
      revalidateFirstPage: !isPaused,
      revalidateOnFocus: !isPaused,
      keepPreviousData: true,
    },
  );
  const sightings = useMemo(() => data?.flat() ?? [], [data]);

  return {
    sightings,
    isLoading,
    hasFailed: !!error && !data,
    hasMore: data?.length === size && data.at(-1)?.length === PAGE,
    more: useCallback(() => void setSize((size) => size + 1), [setSize]),
    refresh: useCallback(() => void mutate(), [mutate]),
  };
}

/** Whose plates are known, undefined until the server has told. */
export function useKnownPlates(isWanted = true): KnownPlate[] | undefined {
  const isAdmin = useIsAdmin();
  const { data } = useSWR<KnownPlate[]>(
    isAdmin && isWanted ? "plates/known" : null,
  );
  return data;
}

/** Plates that come by again and again without a name. */
export function useRegularPlates(isPaused: boolean) {
  const { data } = useSWR<RegularPlate[]>("plates/regulars", {
    revalidateOnFocus: !isPaused,
    refreshInterval: isPaused ? 0 : 2 * QUIET_INTERVAL,
  });
  return data;
}

/**
 * Say what a plate says, or whose it is. Each one tells whether that could be saved. The
 * list of vehicles has to be refreshed by whoever shows it.
 */
export function useChangePlates() {
  const { t } = useTranslation(["views/plates"]);
  const { mutate } = useSWRConfig();

  const save = useCallback(
    async (saving: Promise<unknown>, message: string) => {
      try {
        await saving;
      } catch (e) {
        const isInvalid = isAxiosError(e) && e.response?.status === 422;
        toast.error(t(isInvalid ? "invalid" : "failed"));
        return false;
      }

      await mutate((key) =>
        PLATES.test(String(Array.isArray(key) ? key[0] : key)),
      );
      toast.success(message);
      return true;
    },
    [mutate, t],
  );

  const correct = useCallback(
    (id: string, plate: string | null) =>
      save(
        axios.put(`plates/sightings/${encodeURIComponent(id)}`, { plate }),
        plate === null ? t("correct.taken") : t("correct.saved", { plate }),
      ),
    [save, t],
  );
  const add = useCallback(
    (plate: string, name: string) =>
      save(
        axios.post("plates/known", { plate, name }),
        t("known.added", { plate, name }),
      ),
    [save, t],
  );
  const remove = useCallback(
    (plate: string) =>
      save(
        axios.delete(`plates/known/${encodeURIComponent(plate)}`),
        t("known.removed", { plate }),
      ),
    [save, t],
  );

  return { correct, add, remove };
}

/** Turn reading plates on or off for all cameras, or forget what was read. */
export function usePlatesSettings() {
  const { t } = useTranslation(["views/plates"]);
  const { mutate } = useSWRConfig();

  const turn = useCallback(
    async (isOn: boolean) => {
      try {
        const [{ data: config }, { data: saved }] = await Promise.all([
          axios.get<FrigateConfig>("config"),
          axios.get<SavedSettings>("builder/settings"),
        ]);
        const cameras = Object.values(config.cameras).filter(
          ({ name, enabled }) => enabled && !isReplayCamera(name),
        );
        // there are no plates to read without vehicles
        const look =
          isOn && !looksForVehicles(config)
            ? changeLook(
                { config, saved, cameras },
                null,
                "cars",
                labelOptions("cars", knownLabels(config)).filter(hasPlate),
              )
            : null;
        // those with a setting of their own follow as well
        const own = Object.entries(saved.cameras ?? {})
          .filter(([, camera]) => camera.plates?.enabled !== undefined)
          .map(([name]) => name);
        const config_data: Record<string, unknown> = {
          ...look?.config_data,
          plates: { enabled: isOn },
        };

        if (own.length > 0) {
          const changed = (config_data.cameras ?? {}) as Record<string, object>;
          config_data.cameras = {
            ...changed,
            ...Object.fromEntries(
              own.map((name) => [
                name,
                { ...changed[name], plates: { enabled: isOn } },
              ]),
            ),
          };
        }

        await axios.put("config/set", {
          requires_restart: 0,
          config_data,
          update_topics: [
            ...(look ? topicsOf(look) : []),
            "config/cameras/*/plates",
            ...own.map((name) => `config/cameras/${name}/plates`),
          ],
        });
      } catch {
        toast.error(t("failed"));
        return false;
      }

      await Promise.all([mutate("config"), mutate("plates")]);
      return true;
    },
    [mutate, t],
  );

  const forget = useCallback(async () => {
    try {
      await axios.delete("plates");
    } catch {
      toast.error(t("failed"));
      return false;
    }

    await mutate((key) => /plates/.test(String(key)));
    toast.success(t("forget.done"));
    return true;
  }, [mutate, t]);

  return { turn, forget };
}

/** Who reads plates at the moment, and what this device could do about it. */
export function usePlateReaders(state: PlatesState | null | undefined) {
  const { pathname } = useLocation();
  const { obstacle, letHelp } = useHelpObstacle();
  const { hasTime } = useServerHelp();
  const work = useSyncExternalStore(plateWork.subscribe, plateWork.getState);

  return {
    isWorking: work.status === "looking" || work.status === "loading",
    others: state?.active.filter((page) => page !== PAGE_ID).length ?? 0,
    isAtModal: !!state?.lent,
    obstacle:
      obstacle ??
      (!hasTime && !isForPeople(pathname)
        ? ("elsewhere" as const)
        : work.status === "failed"
          ? ("failed" as const)
          : null),
    letHelp,
    retry: () => plateWork.retry(),
  };
}

import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";
import { toast, type ToastT } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import { useTrackedObjectUpdate } from "@/api/ws";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useServerHelp } from "@/hooks/use-server-help";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { isForPeople } from "@/lib/people";
import { peopleWork } from "@/lib/people-recognition/peopleWork";
import type { FrigateConfig } from "@/types/frigateConfig";
import type {
  Acquaintance,
  Guess,
  RecognitionState,
  Suggestion,
} from "@/types/people";

/** How often to ask how far it is, in milliseconds. */
const BUSY_INTERVAL = 5000;
const QUIET_INTERVAL = 30_000;

/** Whatever changes once the server knows more about somebody, or less. */
export const RECOGNIZED = /^people\/(groups|guesses|known)$/;

/** Whether people are recognized, and whoever is here may see that. */
export function useIsComparing(): boolean {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const isAdmin = useIsAdmin();
  return isAdmin && (config?.people?.enabled ?? false);
}

/** How far recognizing people has got. For admins only. */
export function useRecognitionState(): RecognitionState | null | undefined {
  const isAdmin = useIsAdmin();
  const { data, error } = useSWR<RecognitionState>(isAdmin ? "people" : null, {
    refreshInterval: (state) =>
      state?.enabled && state.waiting > 0 ? BUSY_INTERVAL : QUIET_INTERVAL,
  });
  return isAdmin ? (data ?? (error ? null : undefined)) : null;
}

/**
 * Who may be the same person. It's asked again as soon as more people were looked at, so
 * only one place on a page should do this.
 *
 * @returns null if nobody is compared, and undefined until it's known
 */
export function useSuggestions(state: RecognitionState | null | undefined) {
  const isComparing = useIsComparing();
  const { data, error, mutate } = useSWR<Suggestion[]>(
    isComparing ? "people/groups" : null,
    { revalidateOnFocus: false },
  );
  const done = state?.done;
  const lastDone = useRef(done);

  useEffect(() => {
    if (lastDone.current !== undefined && lastDone.current !== done) {
      void mutate();
    }

    lastDone.current = done;
  }, [done, mutate]);

  return isComparing ? (data ?? (error ? null : undefined)) : null;
}

/**
 * How well somebody is known.
 *
 * @returns null if that can't be told or doesn't matter, and undefined until it's known
 */
export function useAcquaintance(name: string): Acquaintance | null | undefined {
  const isComparing = useIsComparing();
  const isWanted = isComparing && !!name;
  const { data, error } = useSWR<Record<string, Acquaintance>>(
    isWanted ? "people/known" : null,
    { revalidateOnFocus: false },
  );

  if (!isWanted) {
    return null;
  }

  return data ? (data[name] ?? null) : error ? null : undefined;
}

/** As many as fit in one address. */
const MAX_GUESSES = 100;

/** How long to wait for others that are asked about at the same time, in milliseconds. */
const TOGETHER = 30;

type Asked = {
  resolve: (guess: Guess | null) => void;
  reject: (error: unknown) => void;
};

/** Asks about everybody who comes up at the same moment with a single request. */
class GuessLoader {
  private asked = new Map<string, Asked[]>();

  ask(id: string): Promise<Guess | null> {
    return new Promise((resolve, reject) => {
      if (this.asked.size === 0) {
        window.setTimeout(() => this.send(), TOGETHER);
      }

      this.asked.set(id, [...(this.asked.get(id) ?? []), { resolve, reject }]);

      if (this.asked.size === MAX_GUESSES) {
        this.send();
      }
    });
  }

  private send() {
    const asked = [...this.asked];
    this.asked = new Map();

    if (asked.length === 0) {
      return;
    }

    axios
      .get<Record<string, Guess>>("people/guesses", {
        params: { ids: asked.map(([id]) => id).join() },
      })
      .then(
        ({ data }) =>
          asked.forEach(([id, all]) =>
            all.forEach(({ resolve }) => resolve(data[id] ?? null)),
          ),
        (error: unknown) =>
          asked.forEach(([, all]) =>
            all.forEach(({ reject }) => reject(error)),
          ),
      );
  }
}

const guesses = new GuessLoader();

/**
 * Who somebody without a name may be.
 *
 * @param id - Of the tracked object, or null if there's no need to know
 */
export function useGuess(id: string | null): Guess | null {
  const isComparing = useIsComparing();
  const { data } = useSWR(
    isComparing && id ? ["people/guesses", id] : null,
    ([, id]: [string, string]) => guesses.ask(id),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return data ?? null;
}

/** What keeps this device from looking at people, or null if it does that. */
export type Obstacle =
  /** It can't, or isn't allowed to. */
  | "unavailable"
  /** Somebody has turned it off, or it wants to save its battery or the data. */
  | "off"
  | "battery"
  | "data"
  /** It only takes the time for it on the page with the people. */
  | "elsewhere"
  /** It has tried. */
  | "failed";

/** Who looks at people at the moment, and what this device could do about it. */
export function useLookers(state: RecognitionState | null | undefined) {
  const { pathname } = useLocation();
  const { detection, setIsOn } = useDeviceDetection();
  const help = useServerHelp();
  const work = useSyncExternalStore(peopleWork.subscribe, peopleWork.getState);
  const isWorking = work.status === "looking" || work.status === "loading";
  const { setIsOn: setIsHelping } = help;

  const letHelp = useCallback(() => {
    setIsOn(true);
    setIsHelping(true);
  }, [setIsOn, setIsHelping]);

  const findObstacle = (): Obstacle | null => {
    switch (detection.status) {
      case "unavailable":
        return "unavailable";
      case "held":
        return detection.reason === "battery" ? "battery" : "data";
      case "off":
        return "off";
    }

    if (!help.isOn) {
      return "off";
    }

    if (!help.hasTime && !isForPeople(pathname)) {
      return "elsewhere";
    }

    return work.status === "failed" ? "failed" : null;
  };

  return {
    isWorking,
    /** In people per second, null as long as it's not known. */
    speed: work.status === "looking" ? work.speed : null,
    others: state?.active.filter((page) => page !== PAGE_ID).length ?? 0,
    isAtModal: !!state?.lent,
    obstacle: findObstacle(),
    letHelp,
    retry: () => peopleWork.retry(),
  };
}

/** Turn recognizing people on or off, decide whether it asks, or forget all of it. */
export function useRecognitionSettings() {
  const { t } = useTranslation(["views/people"]);
  const { mutate } = useSWRConfig();

  const change = useCallback(
    async (changes: Partial<NonNullable<FrigateConfig["people"]>>) => {
      try {
        await axios.put("config/set", {
          requires_restart: 0,
          config_data: { people: changes },
        });
      } catch {
        toast.error(t("recognition.failed"), { position: "top-center" });
        return false;
      }

      await Promise.all([mutate("config"), mutate("people")]);
      void mutate("people/groups");
      return true;
    },
    [mutate, t],
  );

  const forget = useCallback(async () => {
    try {
      await axios.delete("people");
    } catch {
      toast.error(t("recognition.failed"), { position: "top-center" });
      return false;
    }

    await mutate("people");
    toast.success(t("recognition.forget.done"), { position: "top-center" });
    return true;
  }, [mutate, t]);

  return { change, forget };
}

type AnswerOptions = {
  position?: ToastT["position"];
  /** Also after it was taken back. */
  onChanged?: () => void;
};

/** Tell who somebody isn't, or that they don't matter. */
export function useAnswers({
  position = "top-center",
  onChanged,
}: AnswerOptions = {}) {
  const { t } = useTranslation(["views/people", "components/names", "common"]);
  const { mutate } = useSWRConfig();

  const post = useCallback(
    async (path: string, body: object, message?: string): Promise<boolean> => {
      const send = async (is_undo: boolean) => {
        try {
          await axios.post(path, { ...body, is_undo });
        } catch {
          toast.error(t("recognition.failed"), { position });
          return false;
        }

        await mutate((key) =>
          RECOGNIZED.test(String(Array.isArray(key) ? key[0] : key)),
        );
        onChanged?.();
        return true;
      };
      const undo = async () => {
        if (await send(true)) {
          const message = t("undone", { ns: "components/names" });
          toast.success(message, { position });
        }
      };
      const isDone = await send(false);

      if (isDone && message) {
        toast.success(message, {
          position,
          action: {
            label: t("button.undo", { ns: "common" }),
            onClick: () => void undo(),
          },
        });
      }

      return isDone;
    },
    [mutate, onChanged, position, t],
  );

  const refuse = useCallback(
    (ids: string[], name: string) =>
      post("people/not", { ids, name }, t("suggestions.refused", { name })),
    [post, t],
  );

  const ignore = useCallback(
    (ids: string[]) => post("people/ignore", { ids }, t("suggestions.ignored")),
    [post, t],
  );

  return { refuse, ignore };
}

/** At most this often, something new gets on the page, in milliseconds. */
const NEWS_INTERVAL = 5000;

/**
 * Tells soon after somebody was recognized, but not all the time.
 *
 * @param isWelcome - Whether nobody minds if something changes. Otherwise, it waits.
 */
export function useRecognitionNews(
  isWelcome: boolean,
  onNews: () => void,
): void {
  const { payload } = useTrackedObjectUpdate();
  const latest = useRef({ isWelcome, onNews });
  const isWaiting = useRef(false);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    latest.current = { isWelcome, onNews };

    if (isWelcome && isWaiting.current) {
      isWaiting.current = false;
      onNews();
    }
  });

  useEffect(() => {
    if (payload?.type === "face" && timer.current === undefined) {
      timer.current = window.setTimeout(() => {
        timer.current = undefined;

        if (latest.current.isWelcome) {
          latest.current.onNews();
        } else {
          isWaiting.current = true;
        }
      }, NEWS_INTERVAL);
    }
  }, [payload]);

  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
      timer.current = undefined;
    },
    [],
  );
}

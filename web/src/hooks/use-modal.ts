import axios from "axios";
import { useEffect } from "react";
import useSWR from "swr";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { FrigateConfig } from "@/types/frigateConfig";
import { ModalState } from "@/types/modal";

const BUSY_INTERVAL = 2000;
const QUIET_INTERVAL = 10_000;

/** The server forgets after 45 seconds that somebody is watching. */
const WATCHING_INTERVAL = 20_000;

const isBusy = (state?: ModalState) =>
  state !== undefined &&
  (state.phase !== "asleep" ||
    state.batch !== null ||
    state.is_batch_wanted ||
    state.accounts.some(({ setup }) => setup && setup.finished_at === null));

/** What the GPUs at Modal are doing, for admins. */
export function useModal(isActive = true) {
  const isAdmin = useIsAdmin();

  return useSWR<ModalState>(isAdmin ? "modal" : null, {
    refreshInterval: (state) =>
      !isActive ? 0 : isBusy(state) ? BUSY_INTERVAL : QUIET_INTERVAL,
  });
}

let viewers = 0;
let timer: number | undefined;
let toldAt = 0;

function tell() {
  if (document.visibilityState !== "visible") {
    return;
  }

  toldAt = Date.now();
  // the live view works without it
  axios.post("modal/watching").catch(() => {});
}

function tellAgain() {
  if (Date.now() - toldAt > WATCHING_INTERVAL / 2) {
    tell();
  }
}

/** Lets the server know that somebody is watching, which wakes the GPU at Modal. */
export function useTellWatching(isWatching: boolean) {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const isWanted =
    isWatching &&
    !config?.local_mode &&
    (config?.modal?.enabled ?? false) &&
    (config?.modal?.live ?? false);

  useEffect(() => {
    if (!isWanted) {
      return;
    }

    // there can be many players, but it's one person
    if (viewers++ === 0) {
      tellAgain();
      timer = window.setInterval(tell, WATCHING_INTERVAL);
      document.addEventListener("visibilitychange", tellAgain);
    }

    return () => {
      if (--viewers === 0) {
        window.clearInterval(timer);
        document.removeEventListener("visibilitychange", tellAgain);
      }
    };
  }, [isWanted]);
}

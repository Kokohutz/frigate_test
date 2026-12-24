import { useSyncExternalStore } from "react";
import useSWR from "swr";
import { useIsAdmin } from "@/hooks/use-is-admin";
import {
  getHelpPreference,
  setHelpPreference,
  subscribeDevicePreference,
} from "@/lib/browser-detection/devicePreference";
import { serverLink } from "@/lib/browser-detection/serverLink";
import { FrigateConfig } from "@/types/frigateConfig";

/** Whether this device looks at pictures for the server, and how many so far. */
export function useServerHelp() {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const isAdmin = useIsAdmin();
  const isOn = useSyncExternalStore(
    subscribeDevicePreference,
    getHelpPreference,
  );
  const { isConnected, answers } = useSyncExternalStore(
    serverLink.subscribe,
    serverLink.getState,
  );

  return {
    /** The pictures can be from every camera, so only admins get to see them. */
    isWanted: isAdmin && (config?.browser_detection?.save ?? false),
    isOn,
    setIsOn: setHelpPreference,
    isConnected,
    answers,
  };
}

import { useContext, useMemo, useSyncExternalStore } from "react";
import { isDesktop } from "react-device-detect";
import useSWR from "swr";
import { AuthContext } from "@/context/auth-context";
import { useIsAdmin } from "@/hooks/use-is-admin";
import {
  getHelpPreference,
  isOnBattery,
  setHelpPreference,
  subscribeDevicePreference,
} from "@/lib/browser-detection/devicePreference";
import { serverLink } from "@/lib/browser-detection/serverLink";
import { noticesPackages } from "@/lib/packages";
import { readsPlates } from "@/lib/plates";
import { searchesWithDevices } from "@/lib/search";
import { getListening, hasSounds } from "@/lib/sounds";
import { FrigateConfig } from "@/types/frigateConfig";

/** Whether this device looks at pictures for the server, and what it has done. */
export function useServerHelp() {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { auth } = useContext(AuthContext);
  // everybody counts as one until it's known who they are
  const isAdmin = useIsAdmin() && !auth.isLoading;
  const isOn = useSyncExternalStore(
    subscribeDevicePreference,
    getHelpPreference,
  );
  const isUnplugged = useSyncExternalStore(
    subscribeDevicePreference,
    isOnBattery,
  );
  const { isConnected, answers } = useSyncExternalStore(
    serverLink.subscribe,
    serverLink.getState,
  );

  /** The pictures can be from every camera, so only admins get to see them. */
  const isWanted = isAdmin && (config?.browser_detection?.save ?? false);

  const hasTime = isDesktop && !isUnplugged;
  const listening = useMemo(() => getListening(config), [config]);

  return {
    isWanted,
    /** Recordings can wait for a device that has power. */
    isWantedForRecordings:
      isWanted && isOn && hasTime && (config?.second_look?.enabled ?? false),
    /** Whether to describe people, so that the server can recognize them. */
    isWantedForPeople: isAdmin && (config?.people?.enabled ?? false),
    /** Whether to read license plates in recordings. */
    isWantedForPlates: isAdmin && readsPlates(config),
    /** Whether to find out in recordings what somebody has left or taken. */
    isWantedForPackages: isAdmin && noticesPackages(config),
    /** Whether to tell what saved pictures show, so that words can find them. */
    isWantedForSearch: isAdmin && searchesWithDevices(config),
    /** Whether to listen to cameras, so that the server knows what can be heard. */
    isWantedForSounds: isAdmin && hasSounds(config),
    /** What to listen for, by the names of the cameras. */
    listening,
    /** Whether this device can also do what nobody waits for. */
    hasTime,
    isOn,
    setIsOn: setHelpPreference,
    isConnected,
    answers,
  };
}

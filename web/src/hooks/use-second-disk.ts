import { useCallback, useEffect, useRef, useState } from "react";
import axios from "axios";
import useSWR from "swr";
import { FrigateConfig } from "@/types/frigateConfig";
import { SecondDiskStatus } from "@/types/secondDisk";

const BUSY_INTERVAL = 2000;
const IDLE_INTERVAL = 30_000;
/** How long the server may take until it does what somebody asked for. */
const REACTION_TIME = 10_000;

/** The first interval starts before there's an answer to go by. */
const getInterval = (disks?: SecondDiskStatus) =>
  !disks || disks.run || !disks.is_checked ? BUSY_INTERVAL : IDLE_INTERVAL;

/**
 * What's on both disks, and what can be done about the second one. For admins only.
 *
 * @param isActive Whether to stay up to date.
 */
export function useSecondDisk(isActive = true) {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const [isExpecting, setIsExpecting] = useState(false);
  const {
    data: disks,
    error,
    mutate,
  } = useSWR<SecondDiskStatus>("second_disk", {
    refreshInterval: !isActive ? 0 : isExpecting ? BUSY_INTERVAL : getInterval,
  });

  const expectChange = useCallback(() => {
    setIsExpecting(true);
    mutate();
  }, [mutate]);

  useEffect(() => {
    if (isExpecting) {
      const timeout = setTimeout(() => setIsExpecting(false), REACTION_TIME);
      return () => clearTimeout(timeout);
    }
  }, [isExpecting]);

  const settings = JSON.stringify(config?.second_disk);
  const formerSettings = useRef(settings);

  useEffect(() => {
    if (formerSettings.current && settings !== formerSettings.current) {
      expectChange();
    }

    formerSettings.current = settings;
  }, [settings, expectChange]);

  const act = useCallback(
    async (action: "look" | "move" | "forget" | "take_over") => {
      await axios.post(`second_disk/${action}`);
      expectChange();
    },
    [expectChange],
  );

  return { disks, error, act };
}

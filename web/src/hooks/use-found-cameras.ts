import { useCallback } from "react";
import axios from "axios";
import useSWR, { useSWRConfig } from "swr";
import type { FoundCameras } from "@/types/cameraFinder";

const KEY = "found_cameras";

/**
 * The cameras that were found in the network. They stay until the page is loaded again,
 * so that one after the other can be added.
 *
 * @param tunnel - The VPN tunnel to look behind, or else it's the network at home
 */
export function useFoundCameras(tunnel?: string) {
  const { data: found, mutate } = useSWR<FoundCameras>([KEY, tunnel], {
    // only when somebody asks for it
    isPaused: () => true,
  });

  /** Look for them, which takes some seconds. */
  const look = useCallback(
    async (network?: string) => {
      const { data } = await axios.post<FoundCameras>("cameras/find", {
        network,
        tunnel,
      });
      await mutate(data, { revalidate: false });
    },
    [mutate, tunnel],
  );

  return { found, look };
}

/** Remembers that one of them has been added. */
export function useMarkAsAdded() {
  const { mutate } = useSWRConfig();

  return useCallback(
    (host: string, camera: string) =>
      mutate<FoundCameras>(
        (key) => Array.isArray(key) && key[0] === KEY,
        (found) =>
          found && {
            ...found,
            cameras: found.cameras.map((one) =>
              one.host === host && !one.added.includes(camera)
                ? { ...one, added: [...one.added, camera] }
                : one,
            ),
          },
        { revalidate: false },
      ),
    [mutate],
  );
}

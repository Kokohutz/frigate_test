import { useMemo } from "react";
import useSWR from "swr";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import useDeepMemo from "@/hooks/use-deep-memo";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";

/**
 * The cameras of a group that the user may see, like on the Live page.
 *
 * @param cameraGroup The name of the group, "default" for all cameras
 */
export function useGroupCameras(cameraGroup: string): CameraConfig[] {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const allowedCameras = useDeepMemo(useAllowedCameras());

  return useMemo(() => {
    const group =
      cameraGroup === "default"
        ? undefined
        : config?.camera_groups[cameraGroup];

    return Object.values(config?.cameras ?? {})
      .filter(
        ({ name, enabled_in_config, ui }) =>
          enabled_in_config &&
          allowedCameras?.includes(name) &&
          (group ? group.cameras.includes(name) : ui.dashboard),
      )
      .sort((a, b) => a.ui.order - b.ui.order);
  }, [config, cameraGroup, allowedCameras]);
}

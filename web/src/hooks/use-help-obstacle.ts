import { useCallback } from "react";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { useServerHelp } from "@/hooks/use-server-help";

/** What keeps this device from doing anything for the server. */
export type HelpObstacle =
  /** It can't, or isn't allowed to. */
  | "unavailable"
  /** Somebody has turned it off, or it wants to save its battery or the data. */
  | "off"
  | "battery"
  | "data";

/** Tells whether something is in the way of this device's help, and how to change that. */
export function useHelpObstacle() {
  const { detection, setIsOn } = useDeviceDetection();
  const { isOn: isHelping, setIsOn: setIsHelping } = useServerHelp();

  const letHelp = useCallback(() => {
    setIsOn(true);
    setIsHelping(true);
  }, [setIsOn, setIsHelping]);

  const findObstacle = (): HelpObstacle | null => {
    switch (detection.status) {
      case "unavailable":
        return "unavailable";
      case "held":
        return detection.reason === "battery" ? "battery" : "data";
      case "off":
        return "off";
      default:
        return isHelping ? null : "off";
    }
  };

  return { obstacle: findObstacle(), letHelp };
}

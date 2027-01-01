import { useSyncExternalStore } from "react";
import {
  isSharpWanted,
  setSharpWanted,
  subscribeSharpPreference,
} from "@/lib/sharp-zoom/preference";
import {
  getIsSharpening,
  subscribeSharpening,
} from "@/lib/sharp-zoom/sharpZoom";

/** Whether this device draws pictures sharper while they're enlarged. */
export function useSharpZoom() {
  const isOn = useSyncExternalStore(subscribeSharpPreference, isSharpWanted);
  const isSharpening = useSyncExternalStore(
    subscribeSharpening,
    getIsSharpening,
  );

  return {
    isOn,
    setIsOn: setSharpWanted,
    /** Whether to show a switch for it, as it makes a difference here. */
    isOffered: !isOn || isSharpening,
  };
}

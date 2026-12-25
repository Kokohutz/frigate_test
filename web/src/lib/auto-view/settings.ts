/** What somebody has chosen for the auto view on this device. */
export type AutoViewSettings = {
  /** What to show while nothing happens. */
  whenQuiet: "cameras" | "dark";
  /** What isn't an alert doesn't come to the front. */
  isAlertsOnly: boolean;
  /** Zooms in on what moves, if this device detects. */
  isAutoZoom: boolean;
  /** Plays a sound whenever a camera comes to the front. */
  hasSound: boolean;
};

export const DEFAULT_SETTINGS: AutoViewSettings = {
  whenQuiet: "cameras",
  isAlertsOnly: false,
  isAutoZoom: true,
  hasSound: false,
};

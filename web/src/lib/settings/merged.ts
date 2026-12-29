import {
  allSettingsViews,
  type MergedView,
  mergedSettingsViews,
  type SettingsSection,
  type SettingsType,
} from "@/types/settings";
import { type SettingsPart, viewsOf } from "./topics";

export type SettingsTarget = { view: SettingsType; section?: SettingsSection };

export const mergedNames = Object.keys(mergedSettingsViews) as MergedView[];

/** Where a name from an address leads to, if there is or was such a view. */
export function findTarget(name: string | null): SettingsTarget | undefined {
  const merged = mergedNames.find((view) => view === name);
  if (merged) {
    return mergedSettingsViews[merged];
  }

  const view = allSettingsViews.find((view) => view === name);
  return view && { view };
}

/** The former views that are a part of these settings now. */
export function mergedInto(part: SettingsPart): MergedView[] {
  const views = viewsOf(part);
  return mergedNames.filter((name) =>
    views.includes(mergedSettingsViews[name].view),
  );
}

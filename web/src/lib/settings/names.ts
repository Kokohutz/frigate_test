import type { TFunction } from "i18next";
import type { SettingsType } from "@/types/settings";
import { getPlace, partKey, viewsOf } from "./topics";

/** The way to a view: topic, page, the part of that page, and for which cameras. */
export function getWay(view: SettingsType, t: TFunction): string[] {
  const place = getPlace(view);
  if (!place) {
    return [];
  }

  const ns = "views/settings";
  const { topic, page, part } = place;
  const way = [
    t(`topics.${topic}.title`, { ns }),
    t(`pages.${page.key}.title`, { ns }),
  ];
  if (page.parts.length > 1) {
    way.push(t(`parts.${partKey(part)}`, { ns }));
  }
  if (viewsOf(part).length > 1) {
    way.push(t(view === part.all ? "scope.all" : "scope.one", { ns }));
  }
  return way;
}

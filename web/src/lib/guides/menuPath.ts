import type { TFunction } from "i18next";
import {
  ALLOWED_VIEWS_FOR_VIEWER,
  mergedSettingsViews,
  settingsViewGroups,
  type SettingsType,
} from "@/types/settings";
import { mergedNames } from "@/lib/settings/merged";
import { getMergedWay, getWay } from "@/lib/settings/names";

/** What `useTranslation` has to load for the names of the menus. */
export const MENU_NAMESPACES = ["common", "views/settings", "views/system"];

const SYSTEM_TABS = [
  "health",
  "general",
  "tuneUp",
  "detection",
  "enrichments",
  "storage",
  "cameras",
];

type MenuTarget = { names: string[]; url?: string };

type Menu = {
  /** What the documentation calls it, in English. */
  path: string[];
  names: string[];
  url: string;
  forViewers?: boolean;
};

/**
 * Everything that the documentation may name by the way through the menus.
 *
 * It names settings like the groups in `settingsViewGroups`, as the
 * documentation of Frigate does. The app has them by topic, and shows that way.
 */
function getMenus(t: TFunction, en: TFunction): Menu[] {
  const settings = { ns: "views/settings" };
  const system = { ns: "views/system" };

  const pages = [
    { key: "settings", url: "/settings", forViewers: true },
    { key: "system", url: "/system" },
    { key: "export", url: "/export", forViewers: true },
  ].map(({ key, ...page }) => ({
    ...page,
    path: [en(`menu.${key}`, { ns: "common" })],
    names: [t(`menu.${key}`, { ns: "common" })],
  }));

  const views = settingsViewGroups.flatMap((group) => {
    const parent = [
      en("menu.settings", { ns: "common" }),
      en(`menu.${group.label}`, settings),
    ];
    const target = (view: SettingsType) => ({
      names: [t("menu.settings", { ns: "common" }), ...getWay(view, t)],
      url: `/settings?page=${view}`,
      forViewers: ALLOWED_VIEWS_FOR_VIEWER.includes(view),
    });

    return [
      // some groups have a single page, which is opened by the group itself
      { path: parent, ...target(group.views[0]) },
      ...group.views.map((view: SettingsType) => ({
        path: [...parent, en(`menu.${view}`, settings)],
        ...target(view),
      })),
    ];
  });

  const merged = mergedNames.map((name) => ({
    path: [
      en("menu.settings", { ns: "common" }),
      en(`menu.${mergedSettingsViews[name].label}`, settings),
      en(`menu.${name}`, settings),
    ],
    names: [t("menu.settings", { ns: "common" }), ...getMergedWay(name, t)],
    url: `/settings?page=${name}`,
  }));

  const tabs = SYSTEM_TABS.map((tab) => ({
    path: [en("menu.system", { ns: "common" }), en(`${tab}.title`, system)],
    names: [t("menu.system", { ns: "common" }), t(`${tab}.title`, system)],
    url: `/system#${tab}`,
  }));

  return [...pages, ...views, ...merged, ...tabs];
}

/**
 * Turns a path like "Settings > System > Second look" from the documentation
 * into the names that these menus have in the language of the user, and into
 * the address of the page, if the user may open it.
 */
export function resolveMenuPath(
  path: string,
  { t, en, isAdmin }: { t: TFunction; en: TFunction; isAdmin: boolean },
): MenuTarget {
  const wanted = path.split(" > ");
  const menu = getMenus(t, en).find((menu) => menu.path.join(" > ") === path);
  if (!menu) {
    return { names: wanted };
  }

  return {
    names: menu.names,
    url: isAdmin || menu.forViewers ? menu.url : undefined,
  };
}

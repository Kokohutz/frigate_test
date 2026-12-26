import type { TFunction } from "i18next";
import {
  ALLOWED_VIEWS_FOR_VIEWER,
  settingsViewGroups,
  type SettingsType,
} from "@/types/settings";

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

type Menu = { key: string; ns: string; url: string; forViewers?: boolean };

/** Everything that the documentation may name by the way through the menus. */
function getMenus(): Menu[][] {
  const settings: Menu = {
    key: "menu.settings",
    ns: "common",
    url: "/settings",
    forViewers: true,
  };
  const system: Menu = { key: "menu.system", ns: "common", url: "/system" };

  const exports: Menu = {
    key: "menu.export",
    ns: "common",
    url: "/export",
    forViewers: true,
  };

  const menus = [[settings], [system], [exports]];
  for (const group of settingsViewGroups) {
    const views = group.views.map((view: SettingsType) => ({
      key: `menu.${view}`,
      ns: "views/settings",
      url: `/settings?page=${view}`,
      forViewers: ALLOWED_VIEWS_FOR_VIEWER.includes(view),
    }));
    // some groups have a single page, which is opened by the group itself
    const parent = { ...views[0], key: `menu.${group.label}` };
    menus.push([settings, parent]);
    menus.push(...views.map((view) => [settings, parent, view]));
  }
  for (const tab of SYSTEM_TABS) {
    menus.push([
      system,
      { key: `${tab}.title`, ns: "views/system", url: `/system#${tab}` },
    ]);
  }

  return menus;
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
  const names = path.split(" > ");
  const menu = getMenus().find(
    (menus) =>
      menus.length === names.length &&
      menus.every(({ key, ns }, i) => en(key, { ns }) === names[i]),
  );
  if (!menu) {
    return { names };
  }

  const target = menu[menu.length - 1];
  return {
    names: menu.map(({ key, ns }) => t(key, { ns })),
    url: isAdmin || target.forViewers ? target.url : undefined,
  };
}

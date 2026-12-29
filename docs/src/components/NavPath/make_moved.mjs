// Writes moved.json, which says where settings are now that the documentation
// names by the groups they used to be in. Run it from the root of the repository
// after the topics of the settings or their names have changed:
//   node --experimental-strip-types docs/src/components/NavPath/make_moved.mjs
import { readFileSync, writeFileSync } from "node:fs";
import { mergedSettingsViews, settingsViewGroups } from "../../../../web/src/types/settings.ts";
import { getPlace, partKey, viewsOf } from "../../../../web/src/lib/settings/topics.ts";

const { menu, topics, pages, parts, scope } = JSON.parse(
  readFileSync("web/public/locales/en/views/settings.json", "utf8"),
);

function getWay(view) {
  const { topic, page, part } = getPlace(view);
  const way = ["Settings", topics[topic].title, pages[page.key].title];
  if (page.parts.length > 1) way.push(parts[partKey(part)]);
  if (viewsOf(part).length > 1) way.push(view === part.all ? scope.all : scope.one);
  return way.join(" > ");
}

const moved = {
  // names that the documentation has always had a little different
  "Settings > Camera configuration > Audio events": getWay("cameraAudioEvents"),
  "Settings > Global configuration > Audio events": getWay("globalAudioEvents"),
  "Settings > Global configuration > License plate recognition": getWay("integrationLpr"),
  "Settings > System > go2rtc Streams": getWay("systemGo2rtcStreams"),
  "Settings > UI": getWay("uiSettings"),
  "Settings > Camera configuration": "Settings",
  "Settings > Global configuration": "Settings",
};
for (const { label, views } of settingsViewGroups) {
  const group = `Settings > ${menu[label]}`;
  moved[group] ??= getWay(views[0]);
  for (const view of views) moved[`${group} > ${menu[view]}`] = getWay(view);
}
for (const [name, { label, view, section }] of Object.entries(mergedSettingsViews)) {
  const way = getWay(view);
  moved[`Settings > ${menu[label]} > ${menu[name]}`] = section ? `${way} > ${parts[name]}` : way;
}
writeFileSync(
  "docs/src/components/NavPath/moved.json",
  JSON.stringify(moved, null, 2) + "\n",
);

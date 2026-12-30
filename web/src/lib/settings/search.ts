import type { TFunction } from "i18next";
import { mergedSettingsViews } from "@/types/settings";
import { mergedInto, type SettingsTarget } from "./merged";
import { partKey, viewsOf, type SettingsTopic } from "./topics";

export type SettingsHit = SettingsTarget & {
  title: string;
  detail: string;
};

type Entry = SettingsHit & { page: string; title: string; words: string };

const NS = "views/settings";
const MOST_HITS = 8;

/** Everything that can be found, with the words that people may use for it. */
export function buildIndex(
  topics: readonly SettingsTopic[],
  t: TFunction,
): Entry[] {
  return topics.flatMap((topic) =>
    topic.pages.flatMap((page) => {
      const title = t(`pages.${page.key}.title`, { ns: NS });
      const description = t(`pages.${page.key}.description`, { ns: NS });
      const topicName = t(`topics.${topic.key}.title`, { ns: NS });
      // people who know the names from before still find the page by them
      const namesOf = (part: SettingsTopic["pages"][number]["parts"][number]) =>
        viewsOf(part)
          .map((view) => t(`menu.${view}`, { ns: NS }))
          .join(" ");

      // a part comes before the whole page if both fit as well
      const entries: Entry[] = [];
      const wordsOf = (key: string) =>
        t(`partWords.${key}`, { ns: NS, defaultValue: "" });
      if (page.parts.length > 1) {
        for (const part of page.parts) {
          entries.push({
            page: page.key,
            view: partKey(part),
            title: t(`parts.${partKey(part)}`, { ns: NS }),
            detail: `${topicName} › ${title}`,
            words: `${namesOf(part)} ${wordsOf(partKey(part))}`,
          });
        }
      }
      for (const name of page.parts.flatMap(mergedInto)) {
        const { view, section } = mergedSettingsViews[name];
        entries.push({
          page: page.key,
          view,
          section,
          title: t(`parts.${name}`, { ns: NS }),
          detail: `${topicName} › ${title}`,
          words: `${t(`menu.${name}`, { ns: NS })} ${wordsOf(name)}`,
        });
      }
      entries.push({
        page: page.key,
        view: partKey(page.parts[0]),
        title,
        detail: topicName,
        words: `${description} ${t(`pages.${page.key}.words`, { ns: NS })} ${
          page.parts.length > 1 ? "" : namesOf(page.parts[0])
        }`,
      });
      return entries;
    }),
  );
}

function split(text: string): string[] {
  return text
    .toLowerCase()
    .split(/[^\p{L}\p{N}+]+/u)
    .filter(Boolean);
}

/** Whether one letter is wrong, missing or too much, or two have changed places. */
function isTypo(word: string, wanted: string): boolean {
  if (wanted.length < 5 || Math.abs(word.length - wanted.length) > 1) {
    return false;
  }

  let start = 0;
  while (start < wanted.length && word[start] === wanted[start]) {
    start++;
  }
  const rest = word.slice(start);
  const wantedRest = wanted.slice(start);
  return (
    rest.slice(1) === wantedRest.slice(1) ||
    rest === wantedRest.slice(1) ||
    rest.slice(1) === wantedRest ||
    (rest[0] === wantedRest[1] &&
      rest[1] === wantedRest[0] &&
      rest.slice(2) === wantedRest.slice(2))
  );
}

function rate(words: string[], wanted: string): number {
  if (words.includes(wanted)) {
    return 3;
  }
  if (words.some((word) => word.startsWith(wanted))) {
    return 2;
  }
  return words.some((word) => isTypo(word, wanted)) ? 1 : 0;
}

/**
 * Finds settings by plain words, like "keep videos longer". Words that say
 * nothing about a setting, like "how do I", are left out.
 */
export function searchSettings(
  index: Entry[],
  query: string,
  ignored: string,
): SettingsHit[] {
  const dull = new Set(split(ignored));
  const typed = split(query);
  const wanted = typed
    // somebody may still be typing the last word
    .filter((word, i) => i === typed.length - 1 || !dull.has(word))
    .map((word) => (word.length > 4 ? word.replace(/(ing|ed|s)$/, "") : word));

  const rated = index
    .map((entry) => {
      const title = split(entry.title);
      const words = split(entry.words);
      const rates = wanted.map((word) =>
        Math.max(rate(title, word) * 1.5, rate(words, word)),
      );
      // what fits a bit in every word is better than what fits well in one
      const fitting = rates.filter((rate) => rate > 0).length / rates.length;
      const score = rates.reduce((sum, rate) => sum + rate, 0) * fitting;
      return { entry, score };
    })
    .filter(({ score }) => score > 0)
    // with as many hits, fewer words mean that it's about little else
    .sort(
      (a, b) =>
        b.score - a.score || a.entry.words.length - b.entry.words.length,
    );

  // a page is listed once, by the part that fits best
  const best = rated[0]?.score ?? 0;
  const seen = new Set<string>();
  return rated
    .filter(({ entry, score }) => {
      if (score * 2 < best || seen.has(entry.page)) {
        return false;
      }
      seen.add(entry.page);
      return true;
    })
    .slice(0, MOST_HITS)
    .map(({ entry: { view, section, title, detail } }) => ({
      view,
      section,
      title,
      detail,
    }));
}

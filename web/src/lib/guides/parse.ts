export type CalloutKind = "note" | "tip" | "info" | "warning" | "danger";

export type GuideHeading = { id: string; depth: number; text: string };

export type GuideBlock =
  | { type: "text"; text: string }
  | ({ type: "heading" } & GuideHeading)
  | {
      type: "callout";
      kind: CalloutKind;
      title: string;
      blocks: GuideBlock[];
    }
  | { type: "tabs"; tabs: { value: string; blocks: GuideBlock[] }[] };

export type GuideContent = {
  blocks: GuideBlock[];
  headings: GuideHeading[];
};

/** Marks links that name a page of the app by the way through its menus. */
export const MENU_LINK = "menu:";

const FRONT_MATTER = /^---\n[\s\S]*?\n---\n/;
const FENCE = /^\s*(`{3,}|~{3,})/;
const HEADING = /^(#{1,6})\s+(.+?)\s*$/;
// what a heading is called in links if it isn't made of its text
const OWN_ID = /\s*\{#([^\s{}]+)\}$/;
const CALLOUT = /^:::(note|tip|info|warning|danger)\s*(.*)$/;
const NAV_PATH = /<NavPath\s+path="([^"]+)"\s*\/>/g;

/** Builds the same ids for headings as the website of the documentation does. */
function createIds() {
  const used = new Map<string, number>();

  return (text: string) => {
    const id = text
      .toLowerCase()
      .replace(/[^\p{L}\p{M}\p{N}\p{Pc} -]/gu, "")
      .replace(/ /g, "-");
    const count = used.get(id) ?? 0;
    used.set(id, count + 1);

    return count ? `${id}-${count}` : id;
  };
}

function linkMenus(line: string) {
  return line.replace(NAV_PATH, (_, path: string) => {
    const target = encodeURIComponent(path).replace(
      /[()]/g,
      (char) => `%${char.charCodeAt(0).toString(16)}`,
    );
    return `[${path}](${MENU_LINK}${target})`;
  });
}

/**
 * Splits a page of the documentation into parts that the app can show. That is
 * Markdown, plus what the website adds to it: boxes with notes, tabs for the
 * ways to change a setting, and paths through the menus.
 */
export function parseGuide(source: string): GuideContent {
  const lines = source.replace(FRONT_MATTER, "").split("\n");

  const getId = createIds();
  const headings: GuideHeading[] = [];
  const blocks: GuideBlock[] = [];
  // what the current line is inside of, from the outside in
  const open = [blocks];
  let fence: string | undefined;

  const addText = (text: string) => {
    const list = open[open.length - 1];
    const last = list[list.length - 1];
    if (last?.type === "text") {
      last.text += `\n${text}`;
    } else {
      list.push({ type: "text", text });
    }
  };

  for (const line of lines) {
    const mark = line.match(FENCE)?.[1];
    if (fence) {
      addText(line);
      if (mark?.startsWith(fence) && line.trim() === mark) {
        fence = undefined;
      }
      continue;
    }
    if (mark) {
      fence = mark;
      addText(line);
      continue;
    }

    const list = open[open.length - 1];
    const heading = line.match(HEADING);
    const callout = line.match(CALLOUT);
    const tab = line.match(/^<TabItem value="([^"]+)"/);

    if (heading) {
      const depth = heading[1].length;
      const text = heading[2]
        .replace(OWN_ID, "")
        .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
        .replace(/[`*]/g, "");
      const id = heading[2].match(OWN_ID)?.[1] ?? getId(text);
      // the name of the guide is already above everything
      if (depth > 1) {
        headings.push({ id, depth, text });
        list.push({ type: "heading", id, depth, text });
      }
    } else if (callout) {
      const inner: GuideBlock[] = [];
      list.push({
        type: "callout",
        kind: callout[1] as CalloutKind,
        title: callout[2],
        blocks: inner,
      });
      open.push(inner);
    } else if (/^<ConfigTabs>/.test(line)) {
      list.push({ type: "tabs", tabs: [] });
    } else if (tab) {
      const inner: GuideBlock[] = [];
      const tabs = list[list.length - 1];
      if (tabs?.type === "tabs") {
        tabs.tabs.push({ value: tab[1], blocks: inner });
      }
      open.push(inner);
    } else if (/^(:::|<\/TabItem>)\s*$/.test(line)) {
      open.pop();
    } else if (!/^(import .* from ".*";|<\/ConfigTabs>)\s*$/.test(line)) {
      addText(linkMenus(line));
    }
  }

  return { blocks, headings };
}

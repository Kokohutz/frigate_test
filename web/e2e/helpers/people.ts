/** A server that knows who was seen, and what they are called, and the page about them. */
import { expect, type Page, type Route } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import type { DeepPartial, BASE_CONFIG } from "../fixtures/mock-data/config";
import type { UserProfile } from "../fixtures/mock-data/profile";
import type { KnownName } from "../../src/hooks/use-names";
import type { Sighting } from "../../src/hooks/use-sightings";
import { kindOf } from "../../src/lib/paths/kinds";
import { PLACEHOLDER_PNG } from "./api-mocker";

export type Seen = Sighting & { name: string };

type Given = {
  ids: string[];
  name: string;
  scores?: Record<string, number>;
  is_undo?: boolean;
};

export type Settings = DeepPartial<typeof BASE_CONFIG>;

type Change = { label: string; name: string; new_name?: string };

const NOW = Math.floor(Date.now() / 1000);

/**
 * Some who were seen one after the other, the first one last.
 *
 * @param ids - What they are called follows after a slash, if they have a name.
 */
export function seen(ids: string[], changes: Partial<Seen> = {}): Seen[] {
  return ids.map((text, i) => {
    const [id, name = ""] = text.split("/");
    return {
      ...{ id, name, label: "person", camera: "front_door" },
      ...{ start_time: NOW - 60 * (i + 1), end_time: NOW - 60 * (i + 1) + 20 },
      ...{ has_clip: true, has_snapshot: true, score: name ? 1 : null },
      ...changes,
    };
  });
}

export class PeopleServer {
  readonly given: Given[] = [];
  /** The other changes, such as a new name for somebody. */
  readonly changes: (Change & { path: string })[] = [];
  isBroken = false;

  /** @param gone - Those who have a name, but no pictures any more. */
  constructor(
    public seen: Seen[],
    private readonly gone: string[] = [],
  ) {}

  /** Answer requests to a path, as long as nothing is broken. */
  protected async on(
    page: Page,
    path: RegExp,
    answer: (route: Route) => object,
  ) {
    await page.route(path, (route) =>
      this.isBroken
        ? route.fulfill({ status: 500, json: { success: false } })
        : route.fulfill({ json: answer(route) }),
    );
  }

  /** @param _settings - What's in the config, for those who change it */
  async install(page: Page, _settings: Settings = {}) {
    await page.route("**/api/names/*/picture.webp", (route) =>
      route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
    );
    await this.on(page, /\/api\/names\/(rename|forget|picture)$/, (route) =>
      this.change(route),
    );
    await this.on(page, /\/api\/names\/sightings\?/, (route) =>
      this.sightings(new URL(route.request().url()).searchParams),
    );
    await this.on(page, /\/api\/names(\?|$)/, (route) =>
      route.request().method() === "GET"
        ? this.names(new URL(route.request().url()).searchParams.get("label")!)
        : this.name(route.request().postDataJSON() as Given),
    );
  }

  protected name(given: Given) {
    const { ids, name, scores } = given;
    const changed = this.seen.filter(({ id }) => ids.includes(id));
    const former = [...new Set(changed.map(({ name }) => name))].map(
      (name): Given => {
        const those = changed.filter((one) => one.name === name);
        const byThemselves = those.filter(({ score }) => score && score < 1);
        return {
          ids: those.map(({ id }) => id),
          name,
          scores: Object.fromEntries(
            byThemselves.map(({ id, score }) => [id, score!]),
          ),
        };
      },
    );
    this.given.push(given);
    this.seen = this.seen.map((one) =>
      ids.includes(one.id)
        ? { ...one, name, score: name ? (scores?.[one.id] ?? 1) : null }
        : one,
    );
    return { success: true, count: ids.length, former };
  }

  protected change(route: Route) {
    const change = route.request().postDataJSON() as Change;
    const path = route.request().url().split("/").at(-1)!;
    this.changes.push({ path, ...change });

    if (path !== "picture") {
      this.seen = this.seen.map((one) =>
        one.name === change.name
          ? { ...one, name: change.new_name ?? "" }
          : one,
      );
    }

    return { success: true, count: 1 };
  }

  private sightings(query: URLSearchParams) {
    const isByItself = query.get("by_itself") === "true";
    const all = this.seen.filter(
      ({ name, label, score }) =>
        name === query.get("name") &&
        kindOf(label) === kindOf(query.get("label")!) &&
        (!isByItself || (score ?? 1) < 1),
    );
    const before = Number(query.get("before") ?? Infinity);
    const left = all.filter(({ start_time }) => start_time < before);
    const sightings = left.slice(0, Number(query.get("limit")));
    return {
      total: all.length,
      next:
        left.length > sightings.length ? sightings.at(-1)!.start_time : null,
      sightings,
    };
  }

  private names(wanted: string): KnownName[] {
    const people = new Map<string, KnownName>();

    for (const { id, name, label, camera, start_time } of this.seen) {
      const kind = kindOf(label);
      const known = people.get(`${kind}/${name}`);

      if (known) {
        known.count += 1;
      } else if (name && (wanted === "all" || kindOf(wanted) === kind)) {
        people.set(`${kind}/${name}`, {
          ...{ kind, label, name, count: 1, camera },
          ...{ last_seen: start_time, last_id: id, picture: `of-${id}` },
        });
      }
    }

    return [
      ...people.values(),
      ...this.gone.map((name) => ({
        ...{ kind: "people", label: "person", name, count: 0 },
        ...{ camera: null, last_seen: null, last_id: null, picture: null },
      })),
    ];
  }
}

/** One of the cameras looks for people. */
const CONFIG: Settings = {
  cameras: { front_door: { detect: { enabled: true } } },
};

type Home = {
  config?: Settings;
  profile?: UserProfile;
};

/** Everything that somebody can see and do on the page. */
export class PeoplePage {
  readonly page: Page;

  constructor(private readonly app: FrigateApp) {
    this.page = app.page;
  }

  get title() {
    return this.page.getByRole("heading", { level: 2 });
  }

  get dialog() {
    return this.page.getByRole("dialog");
  }

  /** Those behind an open drawer or an opened group count, too. */
  get tiles() {
    return this.page.locator('[id^="sighting-"]');
  }

  /** The pictures that somebody has in front of them. */
  get shown() {
    return this.page
      .getByRole("group", { name: "Pictures" })
      .getByRole("button");
  }

  get name() {
    return this.dialog.getByLabel("New name");
  }

  tile(id: string) {
    return this.page.locator(`[id="sighting-${id}"]`).getByRole("button");
  }

  /** Somebody in the list, or in the row above the pictures on a phone. */
  person(name: string) {
    return this.page
      .getByRole("navigation", { name: "Who to show", includeHidden: true })
      .getByRole("link", { name, includeHidden: true });
  }

  button(name: string) {
    return this.page.getByRole("button", { name, exact: true });
  }

  /** The one who's shown larger. */
  async expectOpen(id: string) {
    await expect(this.dialog.locator("img").first()).toHaveAttribute(
      "src",
      new RegExp(`/${id}/thumbnail`),
    );
  }

  /** Take back what the newest message is about. */
  async undo() {
    await this.button("Undo").first().click();
  }

  /** Pick somebody with the right button, or with a long press on a phone. */
  async hold(id: string) {
    const tile = this.tile(id);

    if (this.app.isMobile) {
      await tile.dispatchEvent("touchstart");
      await expect(tile).toHaveAttribute("aria-pressed", "true");
      // the finger goes up
      await tile.dispatchEvent("click", { detail: 1 });
    } else {
      await tile.click({ button: "right" });
    }

    await expect(tile).toHaveAttribute("aria-pressed", "true");
  }

  async open(server: PeopleServer, home: Home = {}, address = "/people") {
    const settings = { config: CONFIG, ...home };
    await this.app.installDefaults(settings);
    await server.install(this.page, settings.config);
    await this.app.goto(address);
  }
}

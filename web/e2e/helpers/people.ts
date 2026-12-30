/** A server that knows who was seen, and what they are called. */
import type { Page, Route } from "@playwright/test";
import type { KnownName } from "../../src/hooks/use-names";
import type { Sighting } from "../../src/hooks/use-sightings";
import { kindOf } from "../../src/lib/paths/kinds";
import { PLACEHOLDER_PNG } from "./api-mocker";

type Seen = Sighting & { name: string };

type Given = { ids: string[]; name: string };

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
      ...{ has_clip: true, has_snapshot: true, ...changes },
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

  async install(page: Page) {
    const on = (path: RegExp, answer: (route: Route) => object) =>
      page.route(path, (route) =>
        this.isBroken
          ? route.fulfill({ status: 500, json: { success: false } })
          : route.fulfill({ json: answer(route) }),
      );
    await page.route("**/api/names/*/picture.webp", (route) =>
      route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
    );
    await on(/\/api\/names\/(rename|forget|picture)$/, (route) =>
      this.change(route),
    );
    await on(/\/api\/names\/sightings\?/, (route) =>
      this.sightings(new URL(route.request().url()).searchParams),
    );
    await on(/\/api\/names(\?|$)/, (route) =>
      route.request().method() === "GET"
        ? this.names(new URL(route.request().url()).searchParams.get("label")!)
        : this.name(route.request().postDataJSON() as Given),
    );
  }

  private name(given: Given) {
    this.given.push(given);
    this.seen = this.seen.map((one) =>
      given.ids.includes(one.id) ? { ...one, name: given.name } : one,
    );
    return { success: true, count: given.ids.length };
  }

  private change(route: Route) {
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
    const all = this.seen.filter(
      ({ name, label }) =>
        name === query.get("name") &&
        kindOf(label) === kindOf(query.get("label")!),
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

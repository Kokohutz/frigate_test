/** A server that knows who looks like whom. */
import type { Page, Route } from "@playwright/test";
import { configFactory, deepMerge } from "../fixtures/mock-data/config";
import type {
  Acquaintance,
  Guess,
  Likeness,
  RecognitionState,
  Suggestion,
} from "../../src/types/people";
import { PeopleServer, type Seen, type Settings } from "./people";

/** Some who are probably the same person, as long as they have no name. */
export type Alike = {
  ids: string[];
  /** Who that may be, unless nobody knows. */
  name?: string;
  by?: Likeness[];
};

type Knowledge = {
  alike?: Alike[];
  known?: Record<string, Acquaintance>;
  state?: Partial<RecognitionState>;
};

type Answer = { ids: string[]; name?: string; is_undo: boolean };

type PeopleSettings = { enabled?: boolean; name_by_face?: boolean };

export class RecognizingServer extends PeopleServer {
  /** Who isn't somebody, and of whom nobody wants to know who they are. */
  readonly answers: (Answer & { path: string })[] = [];
  /** What was changed in the settings. */
  readonly saved: PeopleSettings[] = [];
  /** Every address that somebody has asked, with nobody's ids in it. */
  readonly asked: string[] = [];
  hasForgotten = false;
  alike: Alike[];
  state: RecognitionState = {
    ...{ enabled: true, available: true, name_by_face: true },
    ...{ done: 40, waiting: 0, active: [], lent: 0 },
  };
  private readonly known: Record<string, Acquaintance>;
  /** With the name that it isn't, or none for those who don't matter. */
  private readonly refused = new Set<string>();

  constructor(
    seen: Seen[],
    { alike = [], known = {}, state = {} }: Knowledge = {},
  ) {
    super(seen);
    this.alike = alike;
    this.known = known;
    Object.assign(this.state, state);
  }

  override async install(page: Page, settings: Settings = {}) {
    await super.install(page, settings);
    await page.route(/\/api\/config$/, (route) => {
      const { enabled, name_by_face } = this.state;
      const people = { enabled, name_by_face };
      return route.fulfill({
        json: configFactory(deepMerge({ ...settings }, { people }) as Settings),
      });
    });
    await this.on(page, /\/api\/config\/set$/, (route) => this.save(route));
    await this.on(page, /\/api\/people(\/|\?|$)/, (route) => {
      const { pathname, searchParams } = new URL(route.request().url());
      const path = pathname.replace(/^.*\/api\//, "");
      this.asked.push(path);

      switch (path) {
        case "people/groups":
          return this.suggestions();
        case "people/known":
          return this.known;
        case "people/guesses":
          return this.guesses(searchParams.get("ids")!.split(","));
        case "people/not":
        case "people/ignore":
          return this.refuse(path.split("/")[1], route);
        default:
          return this.describe(route.request().method() === "DELETE");
      }
    });
  }

  private save(route: Route) {
    const { people } = route.request().postDataJSON().config_data as {
      people?: PeopleSettings;
    };

    if (people) {
      this.saved.push(people);
      Object.assign(this.state, people);
    }

    return { success: true };
  }

  private describe(isForgetting: boolean) {
    if (isForgetting) {
      this.hasForgotten = true;
      this.state.done = 0;
      return { success: true };
    }

    return this.state;
  }

  private refuse(path: string, route: Route) {
    const answer = route.request().postDataJSON() as Answer;
    this.answers.push({ path, ...answer });

    for (const id of answer.ids) {
      const key = `${id}/${answer.name ?? ""}`;

      if (answer.is_undo) {
        this.refused.delete(key);
      } else {
        this.refused.add(key);
      }
    }

    return { success: true };
  }

  private suggestions(): Suggestion[] {
    if (!this.state.enabled) {
      return [];
    }

    return this.alike
      .map(({ ids, name = null, by = ["clothes" as const] }) => ({
        ...{ name, by },
        sightings: this.seen.filter(
          ({ id, name: ownName }) =>
            ids.includes(id) &&
            !ownName &&
            !this.refused.has(`${id}/${name ?? ""}`),
        ),
      }))
      .filter(({ sightings }) => sightings.length > 0);
  }

  private guesses(asked: string[]): Record<string, Guess> {
    return Object.fromEntries(
      this.suggestions().flatMap(({ name, by, sightings }) =>
        name
          ? sightings
              .filter(({ id }) => asked.includes(id))
              .map(({ id }) => [id, { name, by: by[0], score: 0.6 }])
          : [],
      ),
    );
  }
}

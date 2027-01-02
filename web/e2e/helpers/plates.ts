/** A server that has read license plates, and the page about them. */
import type { Page, Route } from "@playwright/test";
import type {
  KnownPlate,
  PlateSighting,
  PlatesState,
  RegularPlate,
} from "../../src/types/plates";
import { PLACEHOLDER_PNG } from "./api-mocker";
import { PeopleServer, type Seen, seen, type Settings } from "./people";

type Vehicle = Seen &
  Pick<PlateSighting, "plate" | "is_sure" | "certainty" | "has_plate_picture">;

/**
 * Cars that came by one after the other, the first one last.
 *
 * @param texts - What their plates say. The name follows after a slash if they have one,
 * and a question mark if it's unclear
 */
export function parked(
  texts: string[],
  changes: Partial<Vehicle> = {},
): Vehicle[] {
  return texts.map((text, i) => {
    const [plate, name = ""] = text.replace("?", "").split("/");
    const isSure = !text.includes("?");
    const [vehicle] = seen([`car${i}${name && `/${name}`}`], { label: "car" });
    return {
      ...vehicle,
      ...{ start_time: vehicle.start_time - 60 * i, score: null },
      ...{ plate, is_sure: isSure, certainty: isSure ? 0.98 : 0.6 },
      ...{ has_plate_picture: true, ...changes },
    };
  });
}

export class PlatesServer extends PeopleServer {
  state: PlatesState = {
    ...{ enabled: true, available: true, waiting: 0, active: [], lent: 0 },
  };
  /** Plates that somebody has corrected, by the id of the vehicle. */
  readonly corrected: [string, string | null][] = [];
  readonly searches: string[] = [];
  readonly saved: Record<string, unknown>[] = [];
  regulars: RegularPlate[] = [];
  known: KnownPlate[] = [];
  hasForgotten = false;

  constructor(public vehicles: Vehicle[]) {
    super(vehicles);
  }

  async install(page: Page, settings: Settings = {}) {
    await super.install(page, settings);
    await page.route("**/api/plates/sightings/*/picture", (route) =>
      route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
    );
    await this.on(page, /\/api\/plates$/, (route) => {
      if (route.request().method() === "DELETE") {
        this.hasForgotten = true;
        this.vehicles = [];
      }

      return this.state;
    });
    await this.on(page, /\/api\/plates\/sightings\?/, (route) =>
      this.find(new URL(route.request().url()).searchParams),
    );
    await this.on(page, /\/api\/plates\/sightings\/[^/]+$/, (route) =>
      this.correct(route),
    );
    await this.on(page, /\/api\/plates\/regulars$/, () =>
      this.regulars.filter(
        ({ plate }) => !this.known.some((known) => known.plate === plate),
      ),
    );
    await this.on(page, /\/api\/plates\/known/, (route) =>
      this.changeKnown(route),
    );
    await page.route("**/api/builder/settings", (route) =>
      route.fulfill({ json: { shared: {}, cameras: {} } }),
    );
    await page.route("**/api/config/set", (route) => {
      this.saved.push(route.request().postDataJSON());
      this.state = { ...this.state, enabled: !this.state.enabled };
      return route.fulfill({ json: { success: true } });
    });
  }

  private find(query: URLSearchParams): PlateSighting[] {
    const wanted = query.get("search") ?? "";
    this.searches.push(wanted);
    const before = Number(query.get("before") ?? Infinity);
    return this.vehicles
      .filter(
        ({ plate, is_sure, start_time }) =>
          plate.includes(wanted.toUpperCase()) &&
          !(is_sure && query.get("unsure") === "true") &&
          start_time < before,
      )
      .slice(0, Number(query.get("limit")));
  }

  private correct(route: Route) {
    const id = route.request().url().split("/").at(-1)!;
    const { plate } = route.request().postDataJSON() as {
      plate: string | null;
    };
    this.corrected.push([id, plate]);
    this.vehicles = this.vehicles
      .filter((vehicle) => vehicle.id !== id || plate)
      .map((vehicle) =>
        vehicle.id === id
          ? { ...vehicle, plate: plate!.toUpperCase(), is_sure: true }
          : vehicle,
      );
    return { success: true };
  }

  private changeKnown(route: Route) {
    const request = route.request();

    if (request.method() === "POST") {
      const { plate, name } = request.postDataJSON() as KnownPlate;
      this.known = [...this.known, { plate: plate.toUpperCase(), name }];
    } else if (request.method() === "DELETE") {
      const gone = request.url().split("/").at(-1);
      this.known = this.known.filter(({ plate }) => plate !== gone);
    }

    return this.known;
  }

  /** Everything with the same plate is the same vehicle. */
  protected name(given: Parameters<PeopleServer["name"]>[0]) {
    const answer = super.name(given);
    const plates = this.vehicles
      .filter(({ id, is_sure }) => is_sure && given.ids.includes(id))
      .map(({ plate }) => plate);
    this.vehicles = this.vehicles.map((vehicle) =>
      plates.includes(vehicle.plate) || given.ids.includes(vehicle.id)
        ? { ...vehicle, name: given.name }
        : vehicle,
    );
    this.known = [
      ...this.known.filter(({ plate }) => !plates.includes(plate)),
      ...(given.name
        ? [...new Set(plates)].map((plate) => ({ plate, name: given.name }))
        : []),
    ];
    return answer;
  }
}

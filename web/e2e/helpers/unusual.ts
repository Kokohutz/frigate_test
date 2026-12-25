/** What usually happens in front of the cameras, and what stands out there. */
import type { Page } from "@playwright/test";
import type { Habit, Habits } from "../../src/hooks/use-habits";
import type { UnusualObject } from "../../src/lib/unusual";

/** How many days the server knows about. */
export const DAYS = 27;

/** When others like something that's called normal stand out again. */
const UNTIL = Date.UTC(2026, 6, 14, 12) / 1000;

/** There's one on each day between two hours in UTC, but not at any other time. */
export function habitBetween(
  first: number,
  end: number,
  days: number = DAYS,
): Habit {
  const hours = Array.from({ length: 24 }, (_, hour) => hour);

  return {
    watched: hours.map(() => days),
    seen: hours.map((hour) => (first <= hour && hour < end ? days : 0)),
    accepted: [],
  };
}

/** The server knows people at the front door, and still learns about the backyard. */
export function someHabits(): Habits {
  const camera = { enabled: true, ready: true, days_needed: 7 };

  return {
    front_door: { ...camera, objects: { person: habitBetween(6, 18) } },
    backyard: { ...camera, objects: { person: habitBetween(8, 10, 3) } },
    garage: { ...camera, enabled: false, objects: {} },
  };
}

/** Somebody at the front door at night. */
export function strangerAt(time: number, id = "stranger"): UnusualObject {
  return { id, label: "person", reason: "time", time, days: DAYS, seen: 0 };
}

/** Plays the part of the server that remembers what's called normal. */
export class HabitServer {
  /** What it was asked to change, like "POST stranger". */
  readonly changes: string[] = [];
  /** Why it refuses to change anything. */
  refusal: string | null = null;

  /** @param objects What can be called normal at the front door */
  constructor(
    readonly habits: Habits = someHabits(),
    private readonly objects: UnusualObject[] = [],
  ) {}

  async install(page: Page) {
    await page.route(/\/api\/habits(\/.*)?$/, async (route) => {
      const request = route.request();
      const method = request.method();
      const [name, id] = new URL(request.url()).pathname.split("/").slice(3);

      if (method === "GET") {
        await route.fulfill({ json: this.habits });
        return;
      }

      const target =
        id ?? (name === "accepted" ? request.postDataJSON().id : name);
      this.changes.push(`${method} ${target}`);

      if (this.refusal !== null) {
        const json = { success: false, message: this.refusal };
        await route.fulfill({ status: 400, json });
        return;
      }

      if (method === "POST") {
        this.accept(target);
      } else if (name === "accepted") {
        this.takeBack(target);
      } else {
        this.forget(target);
      }

      await route.fulfill({ json: { success: true, message: "" } });
    });
  }

  accept(id: string) {
    const { label, reason } = this.objects.find((object) => object.id === id)!;
    this.habits.front_door.objects[label].accepted.push({
      id,
      reason,
      until: UNTIL,
    });
  }

  private forget(camera: string) {
    const { objects } = this.habits[camera];

    for (const kind of Object.keys(objects)) {
      objects[kind] = habitBetween(0, 0, 0);
    }
  }

  private takeBack(id: string) {
    for (const habit of Object.values(this.habits.front_door.objects)) {
      habit.accepted = habit.accepted.filter((one) => one.id !== id);
    }
  }
}

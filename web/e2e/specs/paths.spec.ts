/**
 * Where everybody went in the picture of a camera: the page itself, the lines and areas
 * that somebody draws there, the recordings that it plays, the ways into it, and the
 * calculations behind all that.
 */
import { test, expect } from "../fixtures/frigate-test";
import {
  adminProfile,
  restrictedProfile,
  viewerProfile,
} from "../fixtures/mock-data/profile";
import { MessageServer, openMessages, TELEGRAM } from "../helpers/messages";
import {
  DAY,
  HOME,
  HOUR,
  openPaths,
  SAM,
  TIMEZONE,
  walk,
} from "../helpers/paths";
import { SAM as WALKER, START } from "../helpers/recording";
import { HabitServer, someHabits, strangerAt } from "../helpers/unusual";
import {
  readSavedObject,
  type SavedPath,
} from "../../src/lib/browser-detection/identify";
import {
  earlierDayOf,
  labelTimes,
  splitTime,
  startOfDay,
  startOfHour,
} from "../../src/lib/paths/bins";
import { angleTo, compassPoint } from "../../src/lib/paths/direction";
import { wayNear } from "../../src/lib/paths/draw";
import { crossingsOf, type Line, visitsOf } from "../../src/lib/paths/hits";
import { placeArea, placeLine } from "../../src/lib/paths/placement";
import { shiftOfRecordings, shiftToSave } from "../../src/lib/paths/shift";
import { placeAt, type Place, wayOf } from "../../src/lib/paths/way";
import type { CameraConfig } from "../../src/types/frigateConfig";

const WIDE = 16 / 9;

/** A video takes a moment. */
const LONG = { timeout: 15_000 };

test.describe("Where everybody went @high @mobile", () => {
  test("is on the picture and in the list, the newest first", async ({
    frigateApp,
  }) => {
    const paths = await openPaths(frigateApp);
    await expect(paths.picture).toHaveAccessibleName(
      "The paths of 4 objects on the camera's picture",
    );
    await expect(
      paths.page.getByText("4 objects", { exact: true }),
    ).toBeVisible();
    await expect(paths.list).toContainText("Mar 10");
    await expect(paths.rows).toHaveText([
      "Car18:00:00 · 20 s",
      "Person17:00:00 · 20 s",
      "Sam08:00:00 · 20 s",
      "Cat03:00:00 · 20 s",
    ]);

    // each kind has a color of its own
    await expect
      .poll(async () => (await paths.paintAt([0.3, 0.6])).kind)
      .toBe("people");
    expect((await paths.paintAt([0.8, 0.3])).kind).toBe("vehicles");
    expect((await paths.paintAt([0.3, 0.2])).kind).toBe("animals");
    expect((await paths.paintAt([0.5, 0.9])).kind).toBeNull();
  });

  test("can be only some of it, also after a reload", async ({
    frigateApp,
  }) => {
    const paths = await openPaths(frigateApp);
    await expect(paths.chips).toHaveText(["Person2", "Car1", "Cat1"]);
    await paths.chips.filter({ hasText: "Car" }).click();
    await expect(paths.rows).toHaveText([/^Car/]);
    await expect
      .poll(async () => (await paths.paintAt([0.3, 0.6])).kind)
      .toBeNull();
    expect((await paths.paintAt([0.8, 0.3])).kind).toBe("vehicles");

    await paths.chips.filter({ hasText: "Cat" }).click();
    await expect(paths.rows).toHaveText([/^Car/, /^Cat/]);
    await paths.page.reload();
    await expect(paths.rows).toHaveText([/^Car/, /^Cat/]);

    await paths.chips.filter({ hasText: "Car" }).click();
    await paths.chips.filter({ hasText: "Cat" }).click();
    await expect(paths.rows).toHaveCount(4);
  });

  test("can be only what's unusual", async ({ frigateApp }) => {
    const [car, stranger] = ["car", "stranger"].map((id) =>
      strangerAt(DAY + 18 * HOUR, id),
    );
    const server = new HabitServer(someHabits(), [car]);
    server.accept("car");
    const objects = HOME.map((one) => ({
      ...one,
      unusual: [car, stranger].find(({ id }) => id === one.id) ?? null,
    }));
    const paths = await openPaths(frigateApp, { objects });
    await server.install(paths.page);
    await paths.page.reload();

    // the car is normal
    await expect(paths.chips).toHaveText(["Person2", "Car1", "Cat1", /1$/]);
    const only = paths.chips.filter({ hasText: "Unusual" });
    await expect(only).toHaveAttribute("aria-pressed", "false");
    await only.click();
    await expect(paths.rows).toHaveText([/^Person17:00:00.*Unusual time$/]);
    await expect
      .poll(async () => (await paths.paintAt([0.8, 0.3])).kind)
      .toBeNull();
    expect((await paths.paintAt([0.5, 0.7])).kind).toBe("people");

    expect(paths.address.get("unusual")).toBe("1");
    await paths.page.reload();
    await expect(paths.rows).toHaveCount(1);
    await only.click();
    await expect(paths.rows).toHaveCount(4);
  });

  test("can be a part of the day", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, {
      objects: [...HOME, walk("early", { ...SAM_WAY, hour: 0 })],
    });
    await expect(paths.bar("17")).toHaveAccessibleName(/: 1$/);
    await paths.bar("17").click();
    await expect(paths.rows).toHaveText([/^Person17:00:00/]);
    await expect(paths.bar("17")).toHaveAttribute("aria-pressed", "true");
    await expect
      .poll(async () => (await paths.paintAt([0.3, 0.6])).kind)
      .toBeNull();

    // the same one again brings the others back
    await paths.bar("17").click();
    await expect(paths.rows).toHaveCount(5);

    const from = paths.handle("Show from");
    await expect(from).toHaveAttribute("aria-valuetext", "00:00");
    await from.press("ArrowRight");
    await expect(from).not.toHaveAttribute("aria-valuetext", "00:00");
    await expect(paths.rows).toHaveCount(4);
    await from.press("ArrowLeft");
    await expect(paths.rows).toHaveCount(5);
    expect(paths.address.has("part")).toBe(false);
  });

  test("tells who it was, and plays that", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp);
    await expect(paths.rows).toHaveCount(4);
    // not on it, but close enough
    await paths.pointAt([0.3, 0.61]);
    const caption = paths.page.getByText("Mar 10, 08:00:00");
    await expect(caption).toBeVisible();

    if (frigateApp.isMobile) {
      await paths.page
        .getByRole("button", { name: "Play the recording" })
        .click();
    } else {
      await paths.page.mouse.down();
      await paths.page.mouse.up();
    }

    await expect(paths.rows.filter({ hasText: "Sam" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(paths.address.get("object")).toBe("sam");
    // the recordings of that day aren't there any more
    await expect(
      paths.page.getByText("No recordings found for this time"),
    ).toBeVisible();
    await paths.page.getByRole("button", { name: "All paths" }).click();
    await expect(paths.picture).toBeVisible();

    // there's nobody at all
    await paths.pointAt([0.5, 0.95]);
    await expect(caption).toBeHidden();
  });

  test("grows while they are still there", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, { objects: [], query: "" });
    await expect(
      paths.page.getByText("Nothing was tracked here at that time."),
    ).toBeVisible();

    const start = Date.now() / 1000 - 12;
    const tell = (news: object) =>
      frigateApp.ws.sendEvent({
        type: "update",
        after: {
          ...{ id: "1", camera: "front_door", label: "person" },
          ...{ start_time: start, end_time: null },
          ...{ has_clip: true, has_snapshot: false, false_positive: false },
          path_data: pathOf(start, [0.1, 0.5], [0.4, 0.5]),
          ...news,
        },
      });
    tell({ id: "2", camera: "garage" });
    tell({ id: "3", false_positive: true });
    tell({ id: "4", has_clip: false });
    tell({});
    await expect(paths.rows).toHaveText([/^Person.* · still there$/]);
    await expect(paths.picture).toHaveAccessibleName(
      "The path of 1 object on the camera's picture",
    );
    await expect
      .poll(async () => (await paths.paintAt([0.3, 0.5])).kind)
      .toBe("people");
    expect((await paths.paintAt([0.6, 0.5])).kind).toBeNull();

    tell({ path_data: pathOf(start, [0.1, 0.5], [0.8, 0.5]) });
    await expect
      .poll(async () => (await paths.paintAt([0.6, 0.5])).kind)
      .toBe("people");

    tell({ sub_label: ["Sam", 0.9], end_time: start + 11 });
    await expect(paths.rows).toHaveText([/^Sam.* · 11 s$/]);
  });

  test("is asked for again after the connection was lost", async ({
    frigateApp,
  }) => {
    const { page, ws } = frigateApp;
    await page.clock.install();
    const paths = await openPaths(frigateApp);
    await expect(paths.rows).toHaveCount(4);
    expect(paths.requests).toHaveLength(1);
    await ws.goAway();
    ws.comeBack();
    // it takes a break between two attempts
    await expect
      .poll(async () => {
        await page.clock.fastForward(2000);
        return paths.requests.length;
      })
      .toBe(2);
    await expect(paths.rows).toHaveCount(4);
  });

  test("comes day by day if it's a whole week", async ({ frigateApp }) => {
    let goOn = () => {};
    const isWanted = new Promise<void>((resolve) => (goOn = resolve));
    const days = { after: DAY - 6 * 24 * HOUR, before: DAY + 24 * HOUR };
    const paths = await openPaths(frigateApp, {
      objects: [...HOME, walk("monday", { ...SAM_WAY, hour: -6 * 24 + 2 })],
      query: `days=${days.after}-${days.before}`,
      wait: (request) => (request > 0 ? isWanted : undefined),
    });
    // the last day doesn't have to wait for the others
    await expect(paths.rows).toHaveCount(4);
    const progress = paths.page.getByRole("progressbar", {
      name: "Loading the paths",
    });
    await expect(progress).toBeVisible();
    goOn();
    await expect(paths.rows).toHaveCount(5);
    await expect(paths.list).toContainText("Mar 4");
    await expect(progress).toBeHidden();

    const { requests } = paths;
    expect(requests[0].before).toBe(days.before);
    expect(requests.at(-1)!.after).toBe(days.after);

    for (const [i, { after, before }] of requests.entries()) {
      // the server doesn't answer to more than that at once
      expect(before - after).toBeLessThanOrEqual(25 * HOUR);
      expect(after).toBe(requests[i + 1]?.before ?? days.after);
    }
  });

  test("still tells where most of them go on a busy day", async ({
    frigateApp,
  }) => {
    const crowd = Array.from({ length: 500 }, (_, i) =>
      walk(`${i}`, { hour: 9 + i / 100, from: [0.1, 0.5], to: [0.9, 0.5] }),
    );
    const paths = await openPaths(frigateApp, {
      objects: [
        ...crowd,
        walk("bike", {
          ...{ hour: 8, from: [0.1, 0.2], to: [0.9, 0.2] },
          label: "bicycle",
        }),
      ],
    });
    await expect(paths.chips).toHaveText(["Person500", "Bicycle1"]);
    await expect
      .poll(async () => (await paths.paintAt([0.5, 0.2])).kind)
      .toBe("vehicles");
    const lonely = await paths.paintAt([0.5, 0.2]);
    const crowded = await paths.paintAt([0.5, 0.5]);
    expect(crowded.light).toBeGreaterThan(2 * lonely.light);

    // there's nothing left of the others
    await paths.chips.filter({ hasText: "Bicycle" }).click();
    await expect
      .poll(async () => (await paths.paintAt([0.5, 0.5])).kind)
      .toBeNull();
    expect((await paths.paintAt([0.5, 0.2])).kind).toBe("vehicles");
    await paths.chips.filter({ hasText: "Bicycle" }).click();
    await expect
      .poll(async () => (await paths.paintAt([0.5, 0.5])).light)
      .toBeCloseTo(crowded.light, 0);
  });

  test("fits on a small phone", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.setViewportSize({ width: 320, height: 568 });
    const paths = await openPaths(frigateApp, {
      query: `days=${DAY}-${DAY + 24 * HOUR}&line=0.5_0.4_0.5_0.9`,
    });
    await expect(paths.rows).toHaveCount(2);
    const right = await page.evaluate(() =>
      Math.max(
        ...[...document.querySelectorAll("#pageRoot button, #pageRoot img")]
          .map((element) => element.getBoundingClientRect())
          .filter(({ width }) => width > 0)
          .map(({ right }) => right),
      ),
    );
    expect(right).toBeLessThanOrEqual(320);
  });
});

test.describe("Without any paths @high @mobile", () => {
  test("it tells that detection is off", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, {
      objects: [],
      isDetecting: false,
    });
    await expect(
      paths.page.getByText("Detection is off for this camera"),
    ).toBeVisible();
    await expect(
      paths.page.getByRole("link", { name: "Turn it on" }),
    ).toHaveAttribute("href", "/settings?page=cameraDetect&camera=front_door");
  });

  test("viewers can't do anything about that", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, {
      objects: [],
      isDetecting: false,
      profile: viewerProfile(),
    });
    await expect(
      paths.page.getByText("Detection is off for this camera"),
    ).toBeVisible();
    await expect(
      paths.page.getByRole("link", { name: "Turn it on" }),
    ).toHaveCount(0);
  });

  test.describe("because the server had a problem", () => {
    test.use({ expectedErrors: [/500|front_door\/objects/] });

    test("they can be loaded again", async ({ frigateApp }) => {
      const paths = await openPaths(frigateApp, {
        wait: (request) => {
          paths.status = request === 0 ? 500 : 200;
        },
      });
      await expect(
        paths.page.getByText("The paths couldn't be loaded."),
      ).toBeVisible();
      await paths.page.getByRole("button", { name: "Retry" }).click();
      await expect(paths.rows).toHaveCount(4);
      await expect(
        paths.page.getByText("The paths couldn't be loaded."),
      ).toBeHidden();
    });
  });
});

test.describe("The camera @high @mobile", () => {
  test("can be another one, without the line", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, {
      query: `days=${DAY}-${DAY + 24 * HOUR}&line=0.5_0.4_0.5_0.9`,
    });
    const camera = paths.page.getByRole("combobox", { name: "Camera" });
    await expect(camera).toHaveText("Front Door");
    await camera.click();
    await paths.page.getByRole("option", { name: "Garage" }).click();
    await expect(camera).toHaveText("Garage");
    await expect(paths.handle("Move the line")).toHaveCount(0);
    expect(paths.requests.at(-1)).toEqual({
      ...{ camera: "garage", after: DAY, before: DAY + 24 * HOUR },
    });
    expect(paths.address.get("camera")).toBe("garage");
  });

  test("is one that they may see", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, {
      profile: restrictedProfile(["backyard"], { role: "family" }),
      config: { auth: { roles: { family: ["backyard"] } } },
    });
    const camera = paths.page.getByRole("combobox", { name: "Camera" });
    await expect(camera).toHaveText("Backyard");
    await camera.click();
    await expect(paths.page.getByRole("option")).toHaveText(["Backyard"]);
    expect(new Set(paths.requests.map(({ camera }) => camera))).toEqual(
      new Set(["backyard"]),
    );
  });
});

test.describe("A line across the picture @high @mobile", () => {
  const LINE = `days=${DAY}-${DAY + 24 * HOUR}&line=0.5_0.4_0.5_0.9`;

  test("counts who went which way", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp);
    await expect(paths.rows).toHaveCount(4);
    // it's already where most of them go
    await paths.show("Line");
    await expect(paths.rows).toHaveText([
      /^Person17:00:\d\dto the left$/,
      /^Sam08:00:\d\dto the right$/,
    ]);
    await expect(paths.page.getByText("2 crossings")).toBeVisible();
    await expect(paths.side("to the right")).toHaveText("1");

    const left = paths.side("to the left");
    await left.click();
    await expect(left).toHaveAttribute("aria-pressed", "true");
    await expect(paths.rows).toHaveText([/^Person/]);
    await left.click();
    await expect(paths.rows).toHaveCount(2);

    await paths.show("All");
    await expect(paths.rows).toHaveCount(4);
    await expect(paths.handle("Move the line")).toHaveCount(0);
  });

  test("can be moved, and is there again the next time", async ({
    frigateApp,
  }) => {
    const paths = await openPaths(frigateApp, { query: LINE });
    const hint = paths.page.getByText("Drag the line to where people walk.");
    await expect(paths.rows).toHaveCount(2);
    await expect(hint).toBeVisible();
    await paths.drag([0.5, 0.75], [0.05, 0.75]);
    await expect(
      paths.page.getByText("Nothing crossed this line."),
    ).toBeVisible();
    await expect(paths.rows).toHaveCount(0);
    const moved = paths.address.get("line");
    expect(moved).toMatch(/^0\.0[45]\d*_0\.4_0\.0[45]\d*_0\.9$/);

    // one end is enough for that
    await paths.drag([0.05, 0.4], [0.95, 0.4]);
    await expect(paths.rows).toHaveCount(3);
    const last = paths.address.get("line");
    expect(last).not.toBe(moved);

    await paths.show("All");
    expect(paths.address.has("line")).toBe(false);
    await paths.show("Line");
    await expect(paths.rows).toHaveCount(3);
    expect(paths.address.get("line")).toBe(last);
    // they know how that works by now
    await expect(hint).toBeHidden();
  });

  test("can be moved with keys", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, { query: LINE });
    const end = paths.handle("Move end 1 of the line");
    await expect(paths.rows).toHaveCount(2);
    await expect(end).toHaveAttribute(
      "aria-valuetext",
      "50% from the left, 40% from the top",
    );

    // below the way of one of them
    for (let i = 0; i < 5; i++) {
      await end.press("Shift+ArrowDown");
    }

    await expect(end).toHaveAttribute(
      "aria-valuetext",
      "50% from the left, 65% from the top",
    );
    await expect(paths.rows).toHaveText([/^Person/]);
    await end.press("ArrowLeft");
    await expect(end).toHaveAttribute("aria-valuetext", /^49% from the left/);
  });
});

test.describe("An area in the picture @high @mobile", () => {
  const AREA = "area=0.45_0.4_0.65_0.4_0.65_0.9_0.45_0.9";

  test("tells who was there, and for how long", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, {
      query: `days=${DAY}-${DAY + 24 * HOUR}&${AREA}`,
    });
    await expect(paths.rows).toHaveText([
      "Person17:00:06 · 5 s",
      "Sam08:00:08 · 5 s",
    ]);
    await expect(paths.page.getByText("2 visits")).toBeVisible();

    // up from the way of the one who goes further down
    await paths.drag([0.55, 0.8], [0.55, 0.57]);
    await expect(paths.rows).toHaveText([/^Sam/]);
    // it stops at the edge of the picture
    await paths.drag([0.55, 0.4], [0.55, 0.05]);
    await expect(paths.handle("Move corner 1 of the area")).toHaveAttribute(
      "aria-valuetext",
      "45% from the left, 0% from the top",
    );
    await expect(
      paths.page.getByText("Nothing was in this area."),
    ).toBeVisible();
  });

  test("starts where most of them go", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp);
    await expect(paths.rows).toHaveCount(4);
    await paths.show("Area");
    await expect(paths.handle("Move the area")).toBeVisible();
    await expect(paths.rows.filter({ hasText: "Sam" })).toHaveCount(1);
    await expect(paths.rows.filter({ hasText: "Person" })).toHaveCount(1);
  });
});

test.describe("Their recordings @high @mobile", () => {
  // there after 10.7 seconds, and back after 29.3
  const CROSSED = { objects: [WALKER], query: "line=0.5_0.7_0.5_1" };

  test("start right before, with the path on top", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, CROSSED);
    await expect(paths.rows).toHaveText([/to the left$/, /to the right$/]);
    await paths.rows.last().click();
    const { recording } = paths;
    let second = 0;
    await expect
      .poll(async () => (second = await recording.second()), LONG)
      .toBeGreaterThan(7);
    expect(second).toBeLessThan(11);
    await expect.poll(() => paths.markerDistance()).toBeLessThan(0.02);

    await expect(
      paths.list.getByRole("link", { name: "History" }),
    ).toHaveAttribute(
      "href",
      `/review?timestamp=front_door_${Math.floor(START + 10.67)}`,
    );
    await expect(
      paths.list.getByRole("link", { name: "Details" }),
    ).toHaveAttribute("href", `/explore?event_id=${WALKER.id}`);

    await paths.page.keyboard.press("Escape");
    await expect(paths.video).toHaveCount(0);
    await expect(paths.picture).toBeVisible();
    expect(paths.address.has("object")).toBe(false);
  });

  test("play one after the other", async ({ frigateApp }) => {
    const paths = await openPaths(frigateApp, CROSSED);
    const { recording } = paths;
    await expect(paths.rows).toHaveCount(2);
    await paths.page.getByRole("button", { name: "Play all" }).click();
    await expect(paths.rows.first()).toHaveAttribute("aria-pressed", "true");
    // it starts three seconds before that
    await expect.poll(() => recording.second(), LONG).toBeGreaterThan(26.6);

    // five seconds after crossing the line, it's the turn of the next one
    await recording.jumpTo(33);
    await expect(paths.rows.last()).toHaveAttribute("aria-pressed", "true");
    await expect
      .poll(async () => {
        const second = await recording.second();
        return 8 < second && second < 12;
      }, LONG)
      .toBe(true);

    await recording.jumpTo(14);
    await expect(paths.video).toHaveCount(0);
    await expect(
      paths.page.getByRole("button", { name: "Play all" }),
    ).toBeVisible();
  });

  test("have to be made first", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.clock.install();
    const start = Date.now() / 1000 - 5;
    const paths = await openPaths(frigateApp, {
      objects: [
        {
          ...{ ...WALKER, start_time: start, end_time: null },
          path: pathOf(start, [0.1, 0.9], [0.4, 0.9]),
        },
      ],
      query: "",
    });
    await paths.rows.click();
    const message = page.getByText("The recording will be there in a moment");
    await expect(message).toBeVisible();
    await page.clock.fastForward(30_000);
    await expect(message).toBeHidden();
  });
});

test.describe("Ways to the paths @high @mobile", () => {
  test("from the menu", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    await frigateApp.goto("/");

    if (isMobile) {
      await page.getByRole("button", { name: "Settings" }).click();
    }

    await page.getByRole("link", { name: "Paths" }).click();
    await expect(page).toHaveURL(/\/paths$/);
    await expect(page.getByRole("radio", { name: "Line" })).toBeVisible();
  });

  test("from a camera, and back", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/#front_door");
    await (
      frigateApp.isMobile
        ? page.getByRole("link", { name: "Paths" })
        : page.getByRole("button", {
            name: "Show where people and vehicles moved",
          })
    ).click();
    await expect(page).toHaveURL(/\/paths\?camera=front_door$/);
    await page.getByRole("button", { name: "Go back" }).click();
    await expect(page).toHaveURL(/\/#front_door$/);
  });

  for (const [when, time, hasDay] of [
    ["today", START + 5, false],
    ["an earlier day", DAY + 8 * HOUR, true],
  ] as const) {
    test(`from a recording of ${when}`, async ({ frigateApp }) => {
      const { page } = frigateApp;
      await openPaths(frigateApp);
      await page.goto(`/review?timestamp=front_door_${time}`);

      if (frigateApp.isMobile) {
        await page.getByRole("button", { name: "Filter" }).click();
        await page.getByRole("button", { name: "Paths" }).click();
      } else {
        await page.getByRole("button", { name: "Actions" }).click();
        await page.getByRole("menuitem", { name: "Paths" }).click();
      }

      await expect(page).toHaveURL(/\/paths/);
      const { searchParams } = new URL(page.url());
      expect(searchParams.get("camera")).toBe("front_door");
      expect(searchParams.get("days")).toBe(
        hasDay ? `${DAY}-${DAY + 24 * HOUR}` : null,
      );
    });
  }
});

test.describe("Quick ways to the paths @high", () => {
  test.skip(({ frigateApp }) => frigateApp.isMobile, "Desktop only");

  test("the command menu", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/");
    await page.keyboard.press("Control+k");
    // nobody types before they see it
    await expect(page.locator("[cmdk-input]")).toBeFocused();
    await page.keyboard.type("paths garage");
    await expect(page.locator("[cmdk-item][aria-selected=true]")).toContainText(
      "Garage",
    );
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/paths\?camera=garage$/);
  });

  test("the camera's menu where only motion counts, also with keys", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/review");
    await page.getByRole("radio", { name: "Motion" }).click();
    await page
      .getByRole("button", { name: "Camera options" })
      .first()
      .press("Enter");
    await page.getByRole("menuitem", { name: "Paths" }).press("Enter");
    await expect(page).toHaveURL(/\/paths\?camera=\w+$/);
  });
});

test.describe("Being told the next time @high @mobile", () => {
  test.use({ timezoneId: TIMEZONE });

  const QUERY = `camera=front_door&days=${DAY}-${DAY + 24 * HOUR}`;
  const LINE = "&labels=person&line=0.5_0.3_0.5_0.9";

  /** The page on which somebody looks at the paths of that day. */
  const open = (
    app: Parameters<typeof openMessages>[0],
    server: MessageServer,
    { query = LINE, profile = adminProfile() } = {},
  ) => {
    server.objects = HOME;
    const path = `/paths?${QUERY}${query}`;
    return openMessages(app, server, { path, profile });
  };

  test("takes two taps", async ({ frigateApp }) => {
    const server = new MessageServer({ channels: TELEGRAM });
    const messages = await open(frigateApp, server);
    const { page } = messages;
    await messages.button("Tell me next time").click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("Person crosses the line – Front Door");
    await expect(dialog.getByRole("status")).toHaveText(
      "In the last 7 days, that would have been 21 messages.",
    );
    // that's all of it, whoever scrolls or not
    await expect(messages.button("Save")).toBeInViewport({ ratio: 1 });
    await expect(messages.chip("Send it to", "Telegram")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await messages.button("Save").click();
    await expect(dialog).toHaveCount(0);
    expect(server.saved).toEqual([
      {
        messages: {
          rules: [
            {
              name: "Person crosses the line – Front Door",
              ...{ objects: ["person"], cameras: ["front_door"] },
              ...{ line: "0.5,0.3,0.5,0.9", channels: ["telegram"] },
            },
          ],
        },
      },
    ]);

    // it's known from then on
    const known = page.getByRole("link", { name: "You'll be told next time" });
    await expect(known).toHaveAttribute("href", "/settings?page=messages");
    await expect(messages.button("Tell me next time")).toHaveCount(0);
  });

  test("can be only at certain times, and one way", async ({ frigateApp }) => {
    const server = new MessageServer({ channels: TELEGRAM });
    const messages = await open(frigateApp, server, {
      query: `${LINE}&side=right`,
    });
    const { page } = messages;
    await messages.button("Tell me next time").click();
    await messages.option("Time of the day", "Between two times").click();
    await page.getByLabel("From", { exact: true }).fill("22:00");
    await page.getByLabel("Until", { exact: true }).fill("22:00");
    await expect(messages.button("Save")).toBeDisabled();
    await page.getByLabel("Until", { exact: true }).fill("05:30");
    await messages.button("Save").click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(server.rule).toMatchObject({
      ...{ direction: "right", start: "22:00", end: "05:30" },
    });
  });

  test("isn't promised where local mode blocks it", async ({ frigateApp }) => {
    const server = new MessageServer(
      { channels: TELEGRAM },
      { local_mode: true },
    );
    server.channels.telegram = { is_blocked: true };
    const messages = await open(frigateApp, server);
    const blocked = messages.page.getByText("Blocked by local mode: Telegram");
    const chip = (name: string) => messages.chip("Send it to", name);

    // these still arrive
    await messages.button("Tell me next time").click();
    await expect(chip("Push notifications")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(blocked).toHaveCount(0);

    await chip("Telegram").click();
    await expect(blocked).toBeVisible();
  });

  test("goes on in the settings if they want more", async ({ frigateApp }) => {
    const server = new MessageServer({ channels: TELEGRAM });
    const messages = await open(frigateApp, server, {
      query: "&labels=person&area=0.2_0.4_0.6_0.4_0.6_0.8_0.2_0.8",
    });
    const { page } = messages;
    await messages.button("Tell me next time").click();
    await messages.button("More options").click();
    await expect(page.getByRole("heading", { name: "New rule" })).toBeVisible();
    await expect(messages.option("Part of the picture", "Area")).toBeChecked();
    await expect(messages.chip("Who or what", "Person")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(messages.handle("Move corner 1 of the area")).toHaveAttribute(
      "aria-valuetext",
      "20% from the left, 40% from the top",
    );
    await messages.button("Save").click();
    await expect(messages.rule("Person – Front Door")).toBeVisible();

    // it's not there again the next time
    await page.goto("/settings?page=messages");
    await expect(messages.button("Add another")).toBeVisible();
    await expect(page.getByRole("heading", { name: "New rule" })).toHaveCount(
      0,
    );
  });

  test("needs something to tell about, and an admin", async ({
    frigateApp,
  }) => {
    const server = new MessageServer({ channels: TELEGRAM });
    const tellMe = frigateApp.page.getByRole("button", {
      name: "Tell me next time",
    });
    const paths = frigateApp.page.getByRole("img", { name: /^The paths? of / });
    // that would be a message for everything
    await open(frigateApp, server, { query: "" });
    await expect(paths).toBeVisible();
    await expect(tellMe).toHaveCount(0);

    await open(frigateApp, server, { profile: viewerProfile() });
    await expect(paths).toBeVisible();
    await expect(tellMe).toHaveCount(0);
  });
});

test.describe("Crossing a line @high @mobile", () => {
  const ACROSS: Line = [
    [0.5, 0.2],
    [0.5, 0.8],
  ];

  test("counts at the moment when it happens", () => {
    const way = wayAlong([0.1, 0.5], [0.9, 0.5]);
    const hits = crossingsOf(way, ACROSS, WIDE);
    expect(hits).toHaveLength(1);
    expect(hits[0].time).toBeCloseTo(DAY + 10, 2);
    expect(directionOf(hits[0].side!, ACROSS)).toBe("right");
  });

  test("has the right direction, however the line was drawn", () => {
    for (const [from, to, direction] of [
      [[0.1, 0.5], [0.9, 0.5], "right"],
      [[0.9, 0.5], [0.1, 0.5], "left"],
      [[0.5, 0.1], [0.5, 0.9], "down"],
      [[0.5, 0.9], [0.5, 0.1], "up"],
    ] as const) {
      // straight across the way
      const [dx, dy] = [(to[1] - from[1]) / 2, (to[0] - from[0]) / 2];
      const line: Line = [
        [0.5 - dx, 0.5 - dy],
        [0.5 + dx, 0.5 + dy],
      ];

      for (const drawn of [line, [line[1], line[0]]] as Line[]) {
        const [hit, ...others] = crossingsOf(wayAlong(from, to), drawn, WIDE);
        expect(others).toEqual([]);
        expect(directionOf(hit.side!, drawn)).toBe(direction);
      }
    }
  });

  test("counts there and back, but not beside the line", () => {
    const both = wayThrough([
      [0.1, 0.5],
      [0.9, 0.5],
      [0.1, 0.5],
    ]);
    expect(
      crossingsOf(both, ACROSS, WIDE).map(({ side }) =>
        directionOf(side!, ACROSS),
      ),
    ).toEqual(["right", "left"]);
    expect(crossingsOf(wayAlong([0.1, 0.9], [0.9, 0.9]), ACROSS, WIDE)).toEqual(
      [],
    );
  });

  test("doesn't count for somebody who walks along it", () => {
    const places = Array.from({ length: 31 }, (_, i): Place => [
      0.5 + 0.004 * (-1) ** i,
      0.25 + i / 60,
    ]);
    expect(crossingsOf(wayThrough(places), ACROSS, WIDE)).toEqual([]);
    // only when they leave it for the other side in the end
    const hits = crossingsOf(
      wayThrough([[0.3, 0.25], ...places, [0.7, 0.75]]),
      ACROSS,
      WIDE,
    );
    expect(hits).toHaveLength(1);
  });
});

test.describe("Being in an area @high @mobile", () => {
  const AREA: Place[] = [
    [0.4, 0.4],
    [0.6, 0.4],
    [0.6, 0.6],
    [0.4, 0.6],
  ];

  test("lasts from the first to the last moment", () => {
    const [visit, ...others] = visitsOf(wayAlong([0.1, 0.5], [0.9, 0.5]), AREA);
    expect(others).toEqual([]);
    expect(visit.time).toBeCloseTo(DAY + 7.5, 2);
    expect(visit.end).toBeCloseTo(DAY + 12.5, 2);
  });

  test("goes on if somebody leaves only for a moment", () => {
    const visitOf = (outside: number) =>
      visitsOf(
        wayThrough(
          [
            [0.5, 0.5],
            [0.62, 0.5],
            [0.5, 0.5],
          ],
          [0, outside, 2 * outside],
        ),
        AREA,
      );
    expect(visitOf(2)).toHaveLength(1);
    expect(visitOf(20)).toHaveLength(2);
  });

  test("counts for whoever stands there, as long as they're there", () => {
    const parked = {
      ...{ id: "car", label: "car", name: null, found_by: null, unusual: null },
      ...{ start_time: DAY, end_time: null },
      path: [[[0.5, 0.5], DAY]] as SavedPath,
    };
    const [visit] = visitsOf(wayOf(readSavedObject(parked)), AREA);
    expect([visit.time, visit.end]).toEqual([DAY, Infinity]);
    parked.path = [[[0.7, 0.5], DAY]];
    expect(visitsOf(wayOf(readSavedObject(parked)), AREA)).toEqual([]);
  });
});

test.describe("A path @high @mobile", () => {
  test("leads through every place where the server has seen them", () => {
    const places: Place[] = [
      [0.1, 0.1],
      [0.5, 0.05],
      [0.9, 0.5],
      [0.98, 0.98],
      [0.4, 0.7],
    ];
    const way = wayThrough(places);

    for (const [i, [x, y]] of places.entries()) {
      const place = placeAt(way, DAY + 2 * i);
      expect(place[0]).toBeCloseTo(x, 5);
      expect(place[1]).toBeCloseTo(y, 5);
    }

    // a smooth line would go too far there
    expect(way.right).toBeLessThanOrEqual(1);
    expect(way.bottom).toBeLessThanOrEqual(1);
  });

  test("waits where somebody stood for a while", () => {
    const way = wayThrough(
      [
        [0.1, 0.5],
        [0.2, 0.5],
        [0.3, 0.5],
        [0.4, 0.5],
      ],
      // the server only notes a place once they have gone on
      [0, 1, 2, 60],
    );
    expect(placeAt(way, DAY + 30)[0]).toBeCloseTo(0.3, 5);
    expect(placeAt(way, DAY + 59.5)[0]).toBeGreaterThan(0.31);
  });

  test("goes at the pace that the server has noted", () => {
    // stands from the second to the fourth place, and goes on slowly then
    const way = wayThrough(
      [
        [0.1, 0.5],
        [0.3, 0.5],
        [0.301, 0.5],
        [0.4, 0.5],
      ],
      [0, 1, 20, 40],
    );
    expect(placeAt(way, DAY + 10)[0]).toBeCloseTo(0.3, 2);
    expect(placeAt(way, DAY + 30)[0]).toBeCloseTo(0.35, 1);
  });

  test("doesn't swing out where a short step follows a long one", () => {
    const way = wayThrough([
      [0.1, 0.5],
      [0.5, 0.5],
      [0.51, 0.51],
      [0.51, 0.9],
    ]);
    expect(way.right).toBeLessThan(0.52);
    expect(way.top).toBeGreaterThan(0.48);
  });

  test("is found close to it, the nearest of them", () => {
    const upper = wayAlong([0.1, 0.4], [0.9, 0.4]);
    const lower = wayAlong([0.1, 0.5], [0.9, 0.5]);
    const size = { width: 1000, height: 500 };
    const nearest = (y: number) => wayNear([upper, lower], [0.5, y], size, 12);
    expect(nearest(0.41)).toBe(upper);
    expect(nearest(0.49)).toBe(lower);
    // more than 12 pixels away from both
    expect(nearest(0.45)).toBeNull();
    expect(wayNear([upper], [0.05, 0.4], size, 12)).toBeNull();
  });

  test("gets a line across it, and an area around it", () => {
    const ways = [
      wayAlong([0.1, 0.6], [0.9, 0.6]),
      wayAlong([0.9, 0.62], [0.1, 0.62]),
    ];
    const [[x1, y1], [x2, y2]] = placeLine(ways, WIDE);
    expect(x2).toBeCloseTo(x1, 2);
    expect(y1).toBeLessThan(0.6);
    expect(y2).toBeGreaterThan(0.62);

    const area = placeArea(ways, WIDE);
    expect(ways.flatMap((way) => visitsOf(way, area))).toHaveLength(2);
    // it has to work without anybody, too
    expect(placeLine([], WIDE).flat().every(isShare)).toBe(true);
    expect(placeArea([], WIDE).flat().every(isShare)).toBe(true);
  });
});

test.describe("The time of the paths @high @mobile", () => {
  test("starts with the hours and days of that place", () => {
    for (const timezone of [TIMEZONE, "UTC+05:30"]) {
      const time = DAY + 8.7 * HOUR;
      expect(startOfHour(time, timezone)).toBe(DAY + 8 * HOUR);
      expect(startOfDay(time, timezone)).toBe(DAY);
      expect(startOfDay(time, timezone, 1)).toBe(DAY + 24 * HOUR);
      expect(startOfDay(time, timezone, -2)).toBe(DAY - 48 * HOUR);
    }
  });

  test("knows days that are shorter than others", () => {
    const berlin = "Europe/Berlin";
    // the clocks go forward on that night
    const sunday = startOfDay(Date.UTC(2026, 2, 29, 12) / 1000, berlin);
    const monday = startOfDay(sunday, berlin, 1);
    expect(monday - sunday).toBe(23 * HOUR);
    expect(splitTime(sunday, monday, 24, berlin)).toHaveLength(24);
    expect(labelTimes(sunday, monday, 4, berlin)).toEqual([
      sunday,
      ...[5, 11, 17].map((hours) => sunday + hours * HOUR),
    ]);

    const week = [
      startOfDay(sunday, berlin, -3),
      startOfDay(sunday, berlin, 4),
    ];
    const days = splitTime(week[0], week[1], 7, berlin);
    expect(days).toHaveLength(8);
    expect(days).toContain(sunday);
    expect(days).toContain(monday);
    expect(labelTimes(week[0], week[1], 7, berlin)).toEqual(days.slice(0, -1));
  });

  test("is a whole day only if that's over", () => {
    expect(earlierDayOf(DAY + 8 * HOUR, TIMEZONE)).toEqual({
      after: DAY,
      before: DAY + 24 * HOUR,
    });
    expect(earlierDayOf(Date.now() / 1000 - HOUR, TIMEZONE)).toBeNull();
  });
});

/** The way that Sam takes. */
const SAM_WAY = { from: [0.1, 0.6], to: [0.9, 0.6] } as const;

/** Walk straight from one place to another within 10 seconds, noted every second. */
function pathOf(start: number, from: Place, to: Place): SavedPath {
  return Array.from({ length: 11 }, (_, i) => [
    [
      from[0] + ((to[0] - from[0]) * i) / 10,
      from[1] + ((to[1] - from[1]) * i) / 10,
    ],
    start + i,
  ]);
}

/** Go straight from one place to another within 20 seconds. */
function wayAlong(from: Place, to: Place) {
  return wayOf(readSavedObject(walk("1", { hour: 0, from, to })));
}

/** Go from one place to the next, by default within 2 seconds. */
function wayThrough(places: Place[], seconds = places.map((_, i) => 2 * i)) {
  return wayOf(
    readSavedObject({
      ...SAM,
      start_time: DAY,
      end_time: DAY + seconds.at(-1)!,
      path: places.map(([x, y], i) => [[x, y], DAY + seconds[i]]),
    }),
  );
}

function directionOf(side: "left" | "right", line: Line) {
  return compassPoint(angleTo(side, line, WIDE));
}

function isShare(value: number) {
  return value >= 0 && value <= 1;
}

test.describe("The time between live detection and recordings @high", () => {
  const cameraWith = (offset: number, isUsed: boolean) =>
    ({
      detect: { annotation_offset: offset },
      measured_shift: { offset: 350, objects: 7, is_used: isUsed },
    }) as CameraConfig;

  test("is as measured, unless somebody has set it", () => {
    expect(shiftOfRecordings(cameraWith(0, true))).toBe(350);
    expect(shiftOfRecordings(cameraWith(-200, false))).toBe(-200);
    expect(shiftOfRecordings(cameraWith(0, false))).toBe(0);
    expect(
      shiftOfRecordings({ detect: { annotation_offset: 100 } } as CameraConfig),
    ).toBe(100);
    expect(shiftOfRecordings()).toBe(0);
  });

  test("is measured again after it was reset", () => {
    expect(shiftToSave(350, cameraWith(-200, false))).toBe("");
    expect(shiftToSave(0, cameraWith(-200, false))).toBe(0);
    expect(shiftToSave(0)).toBe("");
  });
});

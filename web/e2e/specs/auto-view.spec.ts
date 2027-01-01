/**
 * The auto view, a page for a tablet at the wall or a TV: which cameras come to the
 * front, where the pictures go on the screen, and what the page does while nobody is
 * there to look after it.
 */
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { restrictedProfile } from "../fixtures/mock-data/profile";
import { carAt, openAutoView } from "../helpers/auto-view";
import { HabitServer, someHabits, strangerAt } from "../helpers/unusual";
import { Director } from "../../src/lib/auto-view/director";
import {
  Happenings,
  type Happening,
  type Severity,
} from "../../src/lib/auto-view/happenings";
import { arrange, type Rect } from "../../src/lib/auto-view/layout";
import type { CameraConfig } from "../../src/types/frigateConfig";
import type {
  FrigateCameraState,
  FrigateEvent,
  FrigateReview,
  FrigateSounds,
} from "../../src/types/ws";

test.describe("Cameras come to the front @high @mobile", () => {
  test("while something happens there, and for a moment after", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp);
    await expect(view.screen).toContainText("All quiet");
    await expect(view.front).toHaveCount(0);

    view.see("1", "backyard", { start_time: view.now - 35 });
    await expect(view.front).toHaveAccessibleName("Backyard");
    await expect(view.front).toContainText("Person");
    // by the server's clock, whatever the one of this device says
    await expect(view.front).toContainText(/3[5-7] s/);
    await expect(view.page.getByRole("status")).toHaveText(
      "Person at Backyard",
    );
    await expect(view.screen).not.toContainText("All quiet");
    const places = await view.places();
    expect(places["Backyard"].width).toBeGreaterThan(
      places["Front Door"].width * 1.9,
    );

    view.lose("1", "backyard");
    await expect(view.front).toContainText("a moment ago");
    await view.wait(8);
    await expect(view.front).toHaveCount(1);
    await view.wait(3);
    await expect(view.front).toHaveCount(0);
    await expect(view.screen).toContainText("All quiet");
  });

  test("tells what was the last thing while nothing happens", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp, {
      reviews: [carAt("garage", 65)],
    });
    const last = view.screen.getByRole("link", { name: /^Last: / });
    await expect(last).toHaveText("Last: Car at Garage1 minute ago");
    await last.click();
    await expect(view.page).toHaveURL(/\/review/);
  });

  test("also what has been going on since before the page was open", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp);
    const object = {
      id: "1",
      label: "person-verified",
      sub_label: "Sam",
      stationary: false,
      severity: "alert",
      start_time: view.now - 125,
    };
    frigateApp.ws.sendCameraActivity({
      garage: { objects: [object] as never[] },
    });
    await expect(view.front).toHaveAccessibleName("Garage");
    await expect(view.front).toContainText("Sam");
    await expect(view.front).toContainText(/2:0\d min/);
  });

  test("next to each other if several have something to show", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp);
    view.see("1", "garage", { label: "car" });
    await view.wait(1);
    view.see("2", "front_door");
    await expect(view.front).toHaveCount(2);
    // in the order that they always have
    await expect(view.front.first()).toHaveAccessibleName("Front Door");
    await expect(view.front.last()).toContainText("Car");

    // three pictures are too small for a phone
    await view.wait(6);
    view.see("3", "backyard");
    await expect(view.camera("Backyard")).toContainText("Person");
    await expect(view.front).toHaveCount(frigateApp.isMobile ? 2 : 3);
    await expect(view.camera("Garage").getByRole("button")).toHaveCount(
      frigateApp.isMobile ? 1 : 0,
    );
  });

  test("only for alerts, if somebody wants that", async ({ frigateApp }) => {
    const view = await openAutoView(frigateApp);
    view.see("1", "garage", { label: "cat", max_severity: "detection" });
    await expect(view.front).toHaveAccessibleName("Garage");

    const settings = await view.openSettings();
    await settings.getByRole("radio", { name: "Alerts only" }).click();
    await view.wait(11);
    await expect(view.front).toHaveCount(0);

    view.see("2", "backyard");
    await expect(view.front).toHaveAccessibleName("Backyard");
  });

  test("for what's unusual, too, until somebody calls it normal", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const night = strangerAt(Date.now() / 1000, "2");
    const server = new HabitServer(someHabits(), [night]);
    const view = await openAutoView(frigateApp, {
      mock: () => server.install(page),
    });
    view.see("1", "garage");
    view.see("2", "backyard", { max_severity: "detection" });
    await expect(view.front).toHaveAccessibleName("Garage");

    view.see("2", "backyard", { max_severity: "detection", unusual: night });
    await expect(view.front).toHaveCount(2);
    await expect(view.camera("Backyard")).toContainText("Unusual time");
    await expect(view.camera("Garage")).not.toContainText("Unusual");

    // on another device, and this one asks once a minute
    server.accept("2");
    await view.wait(3);
    await view.wait(61);
    view.see("1", "garage");
    await expect(view.front).toHaveCount(1);
    await expect(view.front).toHaveAccessibleName("Garage");
  });

  test("tells about several things without taking up the picture", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp);
    view.see("1", "garage");
    view.see("2", "garage");
    view.see("3", "garage", { sub_label: ["amazon", 0.9] });
    await expect(view.front).toContainText("2 × Person");
    await expect(view.front).toContainText("Amazon");
  });

  test("with a sound that asks for a look", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.addInitScript(() => {
      // browsers stay silent until somebody has used the page
      class Context {
        state = "suspended";
        currentTime = 0;
        resume() {
          if (window.isSoundAllowed) {
            this.state = "running";
          }
          return Promise.resolve();
        }
      }
      class Tone {
        gain = new Proxy({}, { get: () => () => undefined });
        connect = (next: unknown) => next;
        start = () => window.notes++;
        stop = () => undefined;
      }
      Object.assign(window, {
        notes: 0,
        isSoundAllowed: false,
        AudioContext: Context,
        OscillatorNode: Tone,
        GainNode: Tone,
      });
    });
    const view = await openAutoView(frigateApp);
    const settings = await view.openSettings();
    await settings.getByRole("switch", { name: "Sound" }).click();
    await page.keyboard.press("Escape");
    const allow = page.getByRole("button", { name: "Allow sound" });
    await expect(allow).toBeVisible();

    await page.evaluate(() => (window.isSoundAllowed = true));
    await allow.click();
    await expect(allow).toBeHidden();

    const notes = () => page.evaluate(() => window.notes);
    view.see("1", "garage");
    await expect.poll(notes).toBe(2);

    // not again and again on a busy day
    view.see("2", "backyard");
    await expect(view.front).toHaveCount(2);
    expect(await notes()).toBe(2);
    view.lose("2", "backyard");
    await view.wait(11);
    await expect(view.front).toHaveCount(1);
    view.see("3", "backyard");
    await expect.poll(notes).toBe(4);
  });
});

test.describe("Somebody uses the auto view @high @mobile", () => {
  test("a tap brings a camera to the front", async ({ frigateApp }) => {
    const view = await openAutoView(frigateApp);
    const show = view.screen.getByRole("button", {
      name: "Show Garage in front",
    });
    await show.click();
    await expect(view.front).toHaveAccessibleName("Garage");
    await expect(view.screen).toContainText("Garage stays in front");

    // what happens elsewhere is still there to see
    view.see("1", "backyard");
    await expect(view.front).toHaveCount(2);

    await view.page.getByRole("button", { name: "Back to automatic" }).click();
    await expect(view.front).toHaveCount(1);
    await expect(view.front).toHaveAccessibleName("Backyard");

    await show.click();
    await expect(view.front).toHaveCount(2);
    await view.page.keyboard.press("Escape");
    await expect(view.front).toHaveCount(1);

    // nobody remembers it after a while
    await show.click();
    await expect(view.front).toHaveCount(2);
    await view.wait(121);
    await expect(view.front).toHaveCount(1);
  });

  test("the name in a picture leads to that camera", async ({ frigateApp }) => {
    const view = await openAutoView(frigateApp);
    view.see("1", "backyard");
    await view.front.getByRole("link", { name: "Backyard" }).click();
    await expect(view.page).toHaveURL(/\/#backyard$/);
  });

  test("the buttons are only there while they're needed", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp);
    const buttons = view.page.getByTestId("auto-view-buttons");
    await expect(buttons).toBeVisible();
    await view.wait(5);
    await expect(buttons).toBeHidden();

    // a touch where they are only shows them
    const close = await buttons.getByRole("button", {
      name: "Close the auto view",
      includeHidden: true,
    });
    const { x, y } = (await close.boundingBox())!;
    await view.page.mouse.click(x + 5, y + 5);
    await expect(buttons).toBeVisible();
    await expect(view.page).toHaveURL(/\/auto-view$/);
    await close.click();
    await expect(view.page).toHaveURL(/\/$/);
  });

  test("the screen gets dark while nothing happens", async ({ frigateApp }) => {
    const view = await openAutoView(frigateApp, {
      reviews: [carAt("garage", 125)],
    });
    const settings = await view.openSettings();
    await settings
      .getByRole("radio", { name: "Dark screen with a clock" })
      .click();
    await view.page.keyboard.press("Escape");
    const dark = view.page.getByTestId("auto-view-dark");
    await expect(dark).toBeHidden();
    await view.wait(31);
    await expect(dark).toBeVisible();
    await expect(dark).toContainText(/\d:\d\d/);
    await expect(dark).toContainText("Last: Car at Garage2 minutes ago");

    // a touch wakes it, and does nothing to what's behind
    await view.page.mouse.click(150, 200);
    await expect(dark).toBeHidden();
    await expect(view.front).toHaveCount(0);

    await view.wait(31);
    await expect(dark).toBeVisible();
    view.see("1", "garage");
    await expect(dark).toBeHidden();
    await expect(view.front).toHaveAccessibleName("Garage");
  });

  test("it can fill the whole screen", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "There's no keyboard on a phone");
    const view = await openAutoView(frigateApp);
    const isFull = () =>
      view.page.evaluate(() => document.fullscreenElement !== null);
    await view.page.keyboard.press("f");
    await expect.poll(isFull).toBe(true);

    // the other pages have no button for the way back
    await view.page
      .getByRole("button", { name: "Close the auto view" })
      .click();
    await expect.poll(isFull).toBe(false);
  });

  test("it shows the group of cameras that a link asks for", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp, {
      path: "/auto-view?group=outdoor",
    });
    await expect(view.screen.getByRole("group")).toHaveCount(2);
    await expect(view.page).toHaveURL(/\/auto-view$/);

    const settings = await view.openSettings();
    await settings.getByRole("combobox", { name: "Cameras" }).click();
    await view.page.getByRole("option", { name: "All cameras" }).click();
    await expect(view.screen.getByRole("group")).toHaveCount(3);
  });

  test("a guest only sees the cameras that are meant for them", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp, {
      config: { auth: { roles: { guest: ["backyard"] } } },
      profile: restrictedProfile(["backyard"], { role: "guest" }),
    });
    await expect(view.screen.getByRole("group")).toHaveCount(1);
    await expect(view.camera("Backyard")).toBeVisible();
  });
});

test.describe("The auto view looks after itself @high @mobile", () => {
  test("it tells since when the server is gone, and goes on after", async ({
    frigateApp,
  }) => {
    const view = await openAutoView(frigateApp);
    view.see("1", "garage");
    await expect(view.front).toHaveCount(1);

    await view.stopServer();
    await view.wait(6);
    const message = view.screen.getByText(/No connection to Frigate since \d/);
    await expect(message).toBeVisible();

    // that person has left in the meantime
    view.startServer();
    await view.wait(31);
    await expect(message).toBeHidden();
    await view.wait(11);
    await expect(view.front).toHaveCount(0);
    view.see("2", "backyard");
    await expect(view.front).toHaveAccessibleName("Backyard");
  });

  test("it gets a new version of Frigate by itself", async ({ frigateApp }) => {
    const view = await openAutoView(frigateApp);
    let loads = 0;
    view.page.on("load", () => loads++);
    const start_time = view.now;
    view.see("1", "garage", { start_time });
    await expect(view.front).toHaveCount(1);

    // not while there's something to see
    view.version = "0.17.0-7654321";
    const check = view.page.waitForResponse("**/api/version");
    await view.wait(61);
    await check;
    view.see("1", "garage", { start_time });
    await expect(view.front).toContainText(/1:0\d min/);
    expect(loads).toBe(0);

    view.lose("1", "garage");
    await expect(view.front).toContainText("a moment ago");
    await view.wait(11);
    await expect.poll(() => loads).toBe(1);
    await expect(view.screen).toContainText("All quiet");
  });

  test("a picture that doesn't play gets another chance", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const opened: string[] = [];
    const metadata = page.waitForResponse("**/api/go2rtc/streams/front_door**");
    const view = await openAutoView(frigateApp, {
      config: {
        go2rtc: {
          streams: { front_door: ["rtsp://camera"] },
          webrtc: { candidates: [], ice_servers: [] },
        },
      },
      mock: async () => {
        await page.route("**/api/go2rtc/streams/front_door**", (route) =>
          route.fulfill({ json: { producers: [], consumers: [] } }),
        );
        await page.routeWebSocket("**/live/**", (socket) => {
          // never says a word
          opened.push(/live\/(\w+)/.exec(socket.url())![1]);
        });
      },
    });
    // the page thinks again about how to play a camera when it knows more
    await metadata;
    view.see("1", "front_door");
    await expect.poll(() => opened).toEqual(["mse"]);
    await expect
      .poll(async () => {
        await view.wait(1);
        return opened;
      })
      .toEqual(["mse", "jsmpeg"]);
    view.see("1", "front_door");
    await view.wait(50);
    expect(opened).toHaveLength(2);
    await view.wait(11);
    await expect.poll(() => opened).toEqual(["mse", "jsmpeg", "mse"]);
  });

  test("it says so if there's no camera to show", async ({ frigateApp }) => {
    const ui = { dashboard: false };
    await frigateApp.installDefaults({
      config: {
        cameras: { front_door: { ui }, backyard: { ui }, garage: { ui } },
      },
    });
    await frigateApp.goto("/auto-view");
    await expect(frigateApp.page.getByText("No cameras to show")).toBeVisible();
    await frigateApp.page
      .getByRole("link", { name: "Close the auto view" })
      .click();
    await expect(frigateApp.page).toHaveURL(/\/$/);
  });
});

test.describe("Ways to the auto view @medium @mobile", () => {
  test("from the live page", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/");

    if (frigateApp.isMobile) {
      await page.getByRole("button", { name: "Settings" }).click();
    }

    await page.getByRole("link", { name: "Auto view" }).click();
    await expect(page).toHaveURL(/\/auto-view$/);
    await expect(page).toHaveTitle("Auto view - Frigate");
  });

  test("from the command menu", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "There's no keyboard on a phone");
    const { page } = frigateApp;
    await frigateApp.goto("/review");
    await page.keyboard.press("Control+k");
    await page.keyboard.type("auto view");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/auto-view$/);
  });
});

/** Screens in their usual sizes, less the bar at the bottom. */
const SCREENS = [
  [1920, 1032],
  [1280, 752],
  [1024, 720],
  [800, 1232],
  [600, 976],
  [390, 796],
  [844, 342],
  [2560, 1392],
  [3440, 1392],
].map(([width, height]) => ({ width, height }));

test.describe("Places on the screen @high", () => {
  const isApart = (a: Rect, b: Rect) =>
    a.left + a.width <= b.left + 0.1 ||
    b.left + b.width <= a.left + 0.1 ||
    a.top + a.height <= b.top + 0.1 ||
    b.top + b.height <= a.top + 0.1;

  test("every picture is there as a whole, however many there are", () => {
    // wide, square, tall and very wide ones
    const shapes = [16 / 9, 4 / 3, 16 / 9, 9 / 16, 32 / 9];

    for (const screen of SCREENS) {
      for (let count = 1; count <= 12; count++) {
        const aspects = Array.from({ length: count }, (_, i) => shapes[i % 5]);

        for (const front of [[], [0], [count - 1], [0, 1, 2]]) {
          const shown = front.filter((i) => i < count);
          const places = arrange(aspects, shown, screen, 6);
          const what = `${count} cameras, ${shown} in front, ${screen.width}×${screen.height}`;

          places.forEach((place, i) => {
            expect(place.width / place.height, what).toBeCloseTo(aspects[i], 3);
            // half a pixel is nothing that anybody could see
            expect(place.left, what).toBeGreaterThan(-0.5);
            expect(place.top, what).toBeGreaterThan(-0.5);
            expect(place.left + place.width, what).toBeLessThan(
              screen.width + 0.5,
            );
            expect(place.top + place.height, what).toBeLessThan(
              screen.height + 0.5,
            );
            expect(
              places.slice(0, i).every((other) => isApart(place, other)),
              what,
            ).toBe(true);
          });
        }
      }
    }
  });

  test("what's in front is much larger, and the rest can be recognized", () => {
    for (const screen of SCREENS) {
      for (const count of [2, 4, 7, 10]) {
        const aspects = Array<number>(count).fill(16 / 9);
        const [front, ...others] = arrange(aspects, [0], screen, 6);
        const best = Math.min(screen.width, (screen.height * 16) / 9);
        expect(front.width).toBeGreaterThan(best * 0.7);

        for (const { height } of others) {
          expect(height).toBeLessThanOrEqual(front.height / 2);
          expect(height).toBeGreaterThan(40);
        }
      }
    }
  });
});

test.describe("The decision which cameras come to the front @high", () => {
  const T = 1_800_000_000_000;
  const review = {
    alerts: { enabled: true, labels: ["person", "car", "scream"] },
    detections: { enabled: true },
  };
  const cameras = ["front", "back", "gate", "yard"].map(
    (name) => ({ name, review }) as unknown as CameraConfig,
  );
  const names = cameras.map(({ name }) => name);

  /** News about an object. The times are in seconds after the start. */
  const news = (type: string, id: string, camera: string, changes: object) =>
    ({
      type,
      after: {
        id,
        camera,
        label: "person",
        sub_label: null,
        stationary: false,
        max_severity: "alert",
        start_time: T / 1000,
        ...changes,
      },
    }) as unknown as FrigateEvent;

  class Show {
    readonly happenings = new Happenings(cameras, ["amazon"]);
    private readonly director = new Director(names);

    constructor(private readonly maxShots = 4) {}

    see(time: number, id: string, camera: string, changes: object = {}) {
      const event = news("update", id, camera, {
        start_time: T / 1000 + time,
        ...changes,
      });
      this.happenings.noteObject(event, T + time * 1000);
    }

    lose(time: number, id: string, camera: string) {
      this.happenings.noteObject(news("end", id, camera, {}), T + time * 1000);
    }

    /** Everything that the server sees in front of a camera at a time. */
    list(time: number, camera: string, objects: object[]) {
      const state = { objects } as unknown as FrigateCameraState;
      this.happenings.noteState(camera, state, T + time * 1000);
    }

    /** What goes on, as "label" or "label:name". */
    things(time: number) {
      return this.happenings
        .at(T + time * 1000)
        .map(({ label, name }) => (name ? `${label}:${name}` : label));
    }

    /** The cameras in front, with a "-" if it's over there. */
    at(time: number) {
      const now = T + time * 1000;
      return this.director
        .next(this.happenings.at(now), this.maxShots, now)
        .map(({ camera, endedAt }) =>
          endedAt === null ? camera : `${camera}-`,
        )
        .join(" ");
    }
  }

  test("alerts go before everything else", () => {
    const show = new Show();
    show.see(0, "1", "back", { label: "cat", max_severity: "detection" });
    show.see(0, "2", "front", { max_severity: null });
    expect(show.at(0)).toBe("back");
    show.see(6, "2", "front");
    expect(show.at(6)).toBe("front");
    show.see(20, "1", "back", { label: "cat", max_severity: "detection" });
    expect(show.at(20)).toBe("front");
    show.lose(30, "2", "front");
    expect(show.at(30)).toBe("back");
  });

  test("what's unusual goes before that", () => {
    const show = new Show(1);
    const cat = { label: "cat", max_severity: "detection" };
    show.see(0, "1", "front");
    show.see(0, "2", "back", { ...cat, unusual: strangerAt(T / 1000) });
    expect(show.at(0)).toBe("back");
    show.lose(20, "2", "back");
    show.see(20, "3", "back", cat);
    expect(show.at(20)).toBe("front");
  });

  test("somebody who turns out to stay for long is shown again", () => {
    const show = new Show();
    const waits = { stationary: true };
    const stay = { ...strangerAt(T / 1000 + 600), reason: "stay" };
    show.see(0, "1", "front");
    show.see(10, "1", "front", waits);
    show.see(590, "1", "front", waits);
    expect(show.things(590)).toEqual([]);
    show.see(601, "1", "front", { ...waits, unusual: stay });
    expect(show.things(601)).toEqual(["person"]);
    show.see(650, "1", "front", { ...waits, unusual: stay });
    expect(show.things(659)).toEqual(["person"]);
    expect(show.things(661)).toEqual([]);
  });

  test("nothing leaves the front before anybody could see it", () => {
    const show = new Show();
    show.see(0, "1", "back", { label: "cat", max_severity: "detection" });
    expect(show.at(0)).toBe("back");
    // the cat is still there
    show.see(2, "2", "front");
    expect(show.at(2)).toBe("front back");
    expect(show.at(5.1)).toBe("front");
    show.lose(5.5, "2", "front");
    expect(show.at(5.5)).toBe("front- back");
    show.see(6, "3", "gate");
    expect(show.at(6)).toBe("front- back gate");
    expect(show.at(10.6)).toBe("gate");
  });

  test("the latest ones go first, but not all at once", () => {
    const show = new Show(2);
    show.see(0, "1", "front");
    show.see(1, "2", "back");
    expect(show.at(1)).toBe("front back");
    show.see(2, "3", "gate");
    // nobody could have seen yet what those two are about
    expect(show.at(2)).toBe("front back");
    expect(show.at(6.1)).toBe("back gate");

    // somebody new shows up somewhere every second
    let changes = 0;
    let former = "";

    for (let time = 10; time < 70; time++) {
      show.see(time, `new ${time}`, names[(time * 7) % 4]);
      const current = show.at(time);
      changes += current === former ? 0 : 1;
      former = current;
    }

    expect(changes).toBeLessThanOrEqual(25);
  });

  test("what stands still makes room after a while", () => {
    const show = new Show();
    show.see(0, "1", "front", { label: "car" });
    show.see(0, "2", "back");
    show.see(10, "1", "front", { label: "car", stationary: true });
    show.see(10, "2", "back", { stationary: true });
    // nobody needs to look after a parked car
    expect(show.things(10.1)).toEqual(["person"]);
    show.see(60, "2", "back", { stationary: true });
    expect(show.things(69)).toEqual(["person"]);
    expect(show.things(71)).toEqual([]);
    show.see(80, "2", "back");
    expect(show.things(80)).toEqual(["person"]);
  });

  test("nothing stays forever if the server forgets to tell", () => {
    const show = new Show();
    show.see(0, "1", "front");
    expect(show.things(89)).toHaveLength(1);
    expect(show.things(91)).toHaveLength(0);
  });

  test("a list of everything ends what isn't there any more", () => {
    const show = new Show();
    const person = {
      id: "1",
      label: "person-verified",
      sub_label: "Kim",
      stationary: false,
      severity: "alert",
      start_time: T / 1000,
    };
    show.see(0, "1", "front");
    show.see(0, "2", "front", { label: "dog" });
    // it's from before the news
    show.list(1, "front", []);
    expect(show.things(1)).toEqual(["person", "dog"]);
    show.list(5, "front", [person]);
    expect(show.things(5)).toEqual(["person:Kim"]);
    show.lose(6, "1", "front");
    // and so is this one
    show.list(6.5, "front", [person]);
    expect(show.things(6.5)).toEqual([]);
    // that camera has nothing to do with it
    show.see(7, "3", "back");
    show.list(20, "front", []);
    expect(show.things(20)).toEqual(["person"]);
  });

  test("names are told apart from marks like those of a delivery", () => {
    const show = new Show();
    show.see(0, "1", "front", { sub_label: ["Sam", 0.9] });
    show.see(0, "2", "front", { label: "car", sub_label: ["amazon", 0.9] });
    show.see(0, "3", "front", {
      label: "car",
      recognized_license_plate: ["AB 123", 0.9],
    });
    expect(show.things(0)).toEqual(["person:Sam", "amazon", "car:AB 123"]);
  });

  test("sounds count, too", () => {
    const show = new Show();
    const hear = (time: number, label: string) =>
      show.happenings.noteSounds(
        {
          gate: {
            [label]: {
              id: `${T / 1000 + 5}-abc`,
              score: 0.8,
              last_detection: T / 1000 + time,
            },
          },
        } as FrigateSounds,
        T + time * 1000,
      );
    hear(5, "bark");
    expect(severities(show, 5)).toEqual(["detection"]);
    hear(8, "scream");
    expect(severities(show, 8)).toEqual(["alert"]);
    expect(show.at(17.9)).toBe("gate");
    expect(show.at(18.1)).toBe("gate-");
  });

  test("a smoke alarm is an alert, without anybody having to say so", () => {
    const sounds = { enabled: true, listen: ["fire_alarm", "siren"] };
    const hear = (sounds: object, label: string) => {
      const camera = { name: "gate", review, sounds };
      const happenings = new Happenings(
        [camera as unknown as CameraConfig],
        [],
      );
      const sound = { id: `${T / 1000}-abc`, score: 0.8 };
      const heard = { ...sound, last_detection: T / 1000 };
      happenings.noteSounds(
        { gate: { [label]: heard } } as FrigateSounds,
        T + 1000,
      );
      return happenings.at(T + 1000).map(({ severity }) => severity);
    };
    expect(hear(sounds, "fire_alarm")).toEqual(["alert"]);
    expect(hear(sounds, "siren")).toEqual(["detection"]);
    // it's only heard by the server's own detector then
    expect(hear({ ...sounds, listen: [] }, "fire_alarm")).toEqual([
      "detection",
    ]);
    expect(hear({ ...sounds, enabled: false }, "fire_alarm")).toEqual([
      "detection",
    ]);
  });

  test("so does what other systems tell, like a doorbell", () => {
    const show = new Show();
    const item = (detections: string[], objects: string[]) => ({
      camera: "gate",
      severity: "alert",
      data: { detections, objects, audio: [] },
    });
    const tell = (time: number, type: string, before: object, after: object) =>
      show.happenings.noteReview(
        { type, before, after } as unknown as FrigateReview,
        T + time * 1000,
      );
    const person = item(["1"], ["person"]);
    const both = item(["1", "bell"], ["person", "doorbell"]);
    show.see(0, "1", "gate");
    tell(0, "new", person, person);
    expect(show.things(0)).toEqual(["person"]);
    tell(3, "update", person, both);
    expect(show.things(3)).toEqual(["person", "doorbell"]);
    tell(20, "end", both, both);
    expect(show.things(20)).toEqual(["person"]);
  });

  function severities({ happenings }: Show, time: number): Severity[] {
    return happenings
      .at(T + time * 1000)
      .map(({ severity }: Happening) => severity);
  }
});

declare global {
  interface Window {
    notes: number;
    isSoundAllowed: boolean;
  }
}

/** Nothing may be out of reach, as the page can't be scrolled. */
async function expectToFit({ page }: FrigateApp) {
  const { width, height } = page.viewportSize()!;
  const size = await page.evaluate(() => {
    const { scrollWidth, scrollHeight } = document.scrollingElement!;
    return { width: scrollWidth, height: scrollHeight };
  });
  expect(size).toEqual({ width, height });
}

test.describe("The auto view on every device @high @mobile", () => {
  test("everything fits, however the device is held", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const view = await openAutoView(frigateApp);
    view.see("1", "front_door");
    await expect(view.front).toHaveCount(1);

    for (const [width, height] of frigateApp.isMobile
      ? [
          [390, 844],
          [844, 390],
          [320, 568],
        ]
      : [
          [1920, 1080],
          [1280, 800],
          [800, 1280],
        ]) {
      await page.setViewportSize({ width, height });
      await expect
        .poll(async () => {
          const { right, bottom } = (await view.places())["Front Door"];
          return right <= width && bottom <= height - 48;
        })
        .toBe(true);
      await expectToFit(frigateApp);

      for (const place of Object.values(await view.places())) {
        expect(place.left).toBeGreaterThanOrEqual(0);
        expect(place.top).toBeGreaterThanOrEqual(0);
        expect(place.right).toBeLessThanOrEqual(width);
        expect(place.bottom).toBeLessThanOrEqual(height - 48);
      }
    }
  });
});

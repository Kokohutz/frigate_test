/**
 * The objects that this device finds in a live picture: their boxes, what the page
 * tells about them, and the view that follows them.
 *
 * The picture is always the same, and a stand-in finds in it whatever a test wants.
 */
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import type { Page } from "@playwright/test";
import { openPage } from "../helpers/device-detection";
import { openLivePicture, WORKER } from "../helpers/live-picture";
import { PeopleServer, seen } from "../helpers/people";
import { zoomInOn } from "../helpers/zoom";
import type { Box } from "../../src/lib/browser-detection/boxes";
import {
  CameraOperator,
  isWorthFollowing,
  placeOf,
  type Scene,
  shotAt,
  visibleBox,
  WHOLE_PICTURE,
} from "../../src/lib/browser-detection/follow";
import { ObjectTracker } from "../../src/lib/browser-detection/tracker";
import type { Place } from "../../src/lib/paths/way";

const LEFT: Box = [0.3, 0.4, 0.35, 0.6];
const RIGHT: Box = [0.7, 0.4, 0.75, 0.6];

/** The switch that lets the view follow everything that moves. */
function autoZoomOf({ page, isMobile }: FrigateApp) {
  return isMobile
    ? page.getByRole("switch", { name: "Auto zoom" })
    : page
        .getByRole("button", {
          name: /^(Zoom in on what moves|Show the whole picture)$/,
        })
        .and(page.locator(":not([data-testid])"));
}

test.describe("Objects in a live picture @high @mobile", () => {
  test("tells more about the one that was chosen", async ({ frigateApp }) => {
    const { page, ws } = frigateApp;
    const live = await openLivePicture(frigateApp);
    await live.show({ box: LEFT }, { box: RIGHT });
    await expect(live.boxes).toHaveCount(2);

    await live.boxes.first().click();
    const card = page.getByTestId("live-object-card");
    await expect(card).toContainText("Person");
    await expect(card).toContainText("90% sure");
    await expect(card).toContainText("Not saved yet");
    await expect(live.boxes.first()).toHaveAttribute("aria-pressed", "true");
    await expect(live.boxes.last()).toHaveAttribute("aria-pressed", "false");

    // the server follows the same one, which is at the same place
    const { width, height } = { width: 1280, height: 720 };
    const box = LEFT.map((v, i) => v * (i % 2 === 0 ? width : height));
    const after = { id: "123.4-abc", camera: "front_door", label: "person" };
    ws.sendEvent({ type: "new", before: {}, after: { ...after, box } });
    await expect(card).toContainText("Saved");
    await expect(
      card.getByRole("link", { name: "Open in Explore" }),
    ).toHaveAttribute("href", /\/explore\?event_id=123\.4-abc$/);

    await live.boxes.first().click();
    await expect(card).toBeHidden();
  });

  test("late news isn't about whoever has come since", async ({
    frigateApp,
  }) => {
    const { page, ws } = frigateApp;
    const live = await openLivePicture(frigateApp);
    /** The server says where one of its objects was at a time. */
    const tell = (id: string, place: Box, time: number) => {
      const box = place.map((v, i) => v * (i % 2 === 0 ? 1280 : 720));
      const after = { id, camera: "front_door", label: "person", box };
      ws.sendEvent({
        type: "update",
        before: {},
        after: { ...after, frame_time: time / 1000 },
      });
    };
    let walker = LEFT;

    // that shows how far the picture is behind the server
    for (let i = 0; i < 12; i++) {
      walker = [0.05 + i * 0.02, 0.4, 0.1 + i * 0.02, 0.6];
      await live.show({ box: walker });
      await live.look();
      tell("walker", walker, Date.now());
    }

    const before = Date.now();
    await live.show({ box: walker }, { box: RIGHT });
    await expect(live.boxes).toHaveCount(2);
    await live.boxes.last().click();
    const card = page.getByTestId("live-object-card");
    await expect(card).toContainText("Not saved yet");

    // somebody else was there a second before
    tell("former", RIGHT, before - 1000);
    await live.look();
    await expect(card).toContainText("Not saved yet");

    tell("newcomer", RIGHT, Date.now());
    await expect(
      card.getByRole("link", { name: "Open in Explore" }),
    ).toHaveAttribute("href", /\/explore\?event_id=newcomer$/);
  });

  test("tells that the chosen one has left, and then stops", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp);
    await live.show({ box: LEFT });
    await live.boxes.first().click();

    await live.show();
    const card = page.getByTestId("live-object-card");
    await expect(card).toContainText("Has left the picture");
    await expect(live.boxes).toHaveCount(0);
    await expect(card).toBeHidden();
  });
});

type SentMask = {
  cameras: {
    front_door: {
      objects: { filters: { person: { mask: Record<string, object | null> } } };
    };
  };
};

/** What was sent to the settings. */
async function watchSettings(page: Page) {
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/config/set", (route) => {
    sent.push(route.request().postDataJSON());
    return route.fulfill({ json: { success: true, message: "Saved" } });
  });
  return sent;
}

test.describe("Mistakes in a live picture @high @mobile", () => {
  test("something that never moves isn't taken for a person", async ({
    frigateApp,
  }) => {
    const live = await openLivePicture(frigateApp);
    // the picture always stays the same, like clothes on a rack
    await live.show({ box: LEFT, score: 0.75 }, { box: RIGHT });
    await expect(live.boxes).toHaveCount(1);
    await expect.poll(() => live.leftOf(live.boxes.first())).toBeCloseTo(0.7);

    // it walks away, so it was somebody after all
    for (const left of [0.32, 0.34, 0.36, 0.38, 0.4]) {
      await live.show({ box: [left, 0.4, left + 0.05, 0.6], score: 0.75 });
      await live.look();
    }
    await expect.poll(() => live.leftOf(live.boxes.first())).toBeCloseTo(0.4);
  });

  test("a spot can be ignored with one tap, and that be undone", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp);
    const sent = await watchSettings(page);
    await live.show({ box: LEFT });
    await live.boxes.first().click();
    await page.getByRole("button", { name: "Not a person" }).click();
    await expect(page.getByText("this spot is ignored").first()).toBeVisible();
    await expect(page.getByTestId("live-object-card")).toBeHidden();
    const masks = () =>
      sent.map(({ config_data }) =>
        Object.entries(
          (config_data as SentMask).cameras.front_door.objects.filters.person
            .mask,
        ),
      );
    expect(sent).toHaveLength(1);
    expect(sent[0].update_topic).toBe("config/cameras/front_door/objects");
    const [[id, mask]] = masks()[0];
    expect(mask).toEqual({
      friendly_name: "No Person here",
      enabled: true,
      coordinates: "0.310,0.580,0.340,0.580,0.340,0.620,0.310,0.620",
    });

    await page.getByRole("button", { name: "Undo" }).last().click();
    await expect.poll(masks).toHaveLength(2);
    expect(masks()[1]).toEqual([[id, null]]);
  });

  test("tells who it is as soon as it's saved", async ({ frigateApp }) => {
    const { page, ws } = frigateApp;
    const live = await openLivePicture(frigateApp);
    await live.show({ box: LEFT });
    await live.boxes.first().click();
    // the list below the picture asks the same about others
    const who = page
      .getByTestId("live-object-card")
      .getByRole("button", { name: "Who is this?" });
    await expect(who).toBeDisabled();

    const box = LEFT.map((v, i) => v * (i % 2 === 0 ? 1280 : 720));
    const after = { id: "123.4-abc", camera: "front_door", label: "person" };
    ws.sendEvent({ type: "new", before: {}, after: { ...after, box } });
    await expect(who).toBeEnabled();
    await who.click();
    await expect(page.getByLabel("New name")).toBeVisible();

    // there's time to type, also if they leave meanwhile
    await live.show();
    await expect(live.boxes).toHaveCount(0);
    await expect(
      page.getByTestId("live-object-card").getByText("Has left the picture"),
    ).toBeVisible();
    await page.getByLabel("New name").fill("Somebody");
    await expect(page.getByLabel("New name")).toHaveValue("Somebody");
  });

  test("goes on with whoever has got a name", async ({ frigateApp }) => {
    const { page, ws } = frigateApp;
    const live = await openLivePicture(frigateApp);
    const server = new PeopleServer(seen(["123.4-abc"]));
    await server.install(page);
    const follow = (name: string | null) =>
      ws.sendEvent({
        type: "update",
        before: {},
        after: {
          ...{ id: "123.4-abc", camera: "front_door", label: "person" },
          box: LEFT.map((v, i) => v * (i % 2 === 0 ? 1280 : 720)),
          sub_label: name && [name, 1],
        },
      });
    const card = page.getByTestId("live-object-card");
    const name = async (button: string, name: string) => {
      await card.getByRole("button", { name: button }).click();
      await page.getByLabel("New name").fill(name);
      await page.getByLabel("New name").press("Enter");
      await expect(page.getByLabel("New name")).toBeHidden();
    };

    await live.show({ box: LEFT });
    follow(null);
    await live.boxes.first().click();
    await name("Who is this?", "Bob");
    follow("Bob");
    await expect(card.getByRole("heading")).toHaveText("Bob");

    // once they have left, there's nothing more to tell
    await card.getByRole("button", { name: "Change the name" }).click();
    await live.show();
    await expect(card.getByText("Has left the picture")).toBeVisible();
    await page.getByLabel("New name").fill("Bobby");
    await page.getByLabel("New name").press("Enter");
    await expect(card).toHaveCount(0);
    expect(server.given.map(({ name }) => name)).toEqual(["Bob", "Bobby"]);
    // nothing of the dialog is left over the page
    await live.show({ box: RIGHT });
    await live.boxes.first().click();
    await expect(card).toBeVisible();
  });

  test("viewers can't change anything", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp, { isViewer: true });
    await live.show({ box: LEFT });
    await live.boxes.first().click();
    await expect(page.getByTestId("live-object-card")).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Not a person" }),
    ).toHaveCount(0);
  });
});

test.describe("What is magnified @high @mobile", () => {
  /** Too small to be found in the whole picture. */
  const tiny = { box: [0.7, 0.45, 0.72, 0.52] as Box, isTiny: true };
  const PLACE: Place = [0.7, 0.5];
  const isAround = ([left, top, right, bottom]: Box) =>
    left < PLACE[0] && PLACE[0] < right && top < PLACE[1] && PLACE[1] < bottom;

  test("is looked at closely, so small things in it are found", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp);
    await live.show({ box: LEFT }, tiny);
    await expect(live.boxes).toHaveCount(1);
    const before = await live.look(4);
    expect(before.flatMap(({ closeUps }) => closeUps)).toEqual([]);

    await zoomInOn(frigateApp, page.locator("#player-container"), PLACE);
    await expect(live.boxes).toHaveCount(2);
    await expect
      .poll(() => live.leftOf(live.boxes.last()))
      .toBeCloseTo(tiny.box[0]);

    // a slow device takes turns, so it still sees everybody else
    const looks = await live.look(6);
    const parts = looks.filter(({ isPartial }) => isPartial);
    expect(Math.abs(parts.length - looks.length / 2)).toBeLessThanOrEqual(1);
    expect(parts.every(({ closeUps }) => closeUps.length === 1)).toBe(true);
    expect(parts.every(({ closeUps: [part] }) => isAround(part))).toBe(true);
    await expect(live.boxes).toHaveCount(2);

    await page.getByTestId("zoom-map").click();
    await expect.poll(() => live.zoom()).toBe(1);
    await expect(live.boxes).toHaveCount(1);
  });

  test("goes first on a fast device, together with the whole picture", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp, {
      worker: WORKER.replace(
        "half: true",
        "half: true, size: { width: 640, height: 384 }",
      ),
    });
    await live.show({ box: LEFT });
    await expect(live.boxes).toHaveCount(1);
    await zoomInOn(frigateApp, page.locator("#player-container"), PLACE);
    await expect(page.getByTestId("zoom-map")).toBeVisible();
    await live.show({ box: LEFT }, tiny);
    await expect(live.boxes).toHaveCount(2);

    const looks = await live.look(6);
    expect(looks.some(({ isPartial }) => isPartial)).toBe(false);
    expect(looks.every(({ closeUps: [part] }) => part && isAround(part))).toBe(
      true,
    );
  });
});

test.describe("The view follows what moves @high @mobile", () => {
  test("zooms in on someone, and out again once they've left", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp);
    await autoZoomOf(frigateApp).click();
    await live.show({ box: RIGHT });

    await expect.poll(() => live.zoom()).toBeGreaterThan(1.5);
    await expect
      .poll(() => live.offsetOf(live.boxes.first()))
      .toBeLessThan(0.1);
    await expect(page.getByTestId("zoom-map")).toBeInViewport({ ratio: 1 });

    // they walk to the other side
    for (const x of [0.6, 0.5, 0.4]) {
      await live.show({ box: [x, 0.4, x + 0.05, 0.6] });
      await expect
        .poll(() => live.offsetOf(live.boxes.first()))
        .toBeLessThan(0.35);
    }

    await live.show();
    await expect(page.getByTestId("zoom-map")).toBeHidden({
      timeout: 10_000,
    });
    await expect.poll(() => live.zoom()).toBeCloseTo(1);
  });

  test("goes back to the whole picture with a tap on the map", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp);
    await autoZoomOf(frigateApp).click();
    await live.show({ box: RIGHT });

    await page.getByTestId("zoom-map").click();
    await expect.poll(() => live.zoom()).toBe(1);
    await expect(page.getByTestId("zoom-map")).toBeHidden();
    await expect(live.boxes).toHaveCount(1);
  });

  test("whoever moves the picture takes over", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const live = await openLivePicture(frigateApp);
    await autoZoomOf(frigateApp).click();
    await live.show({ box: RIGHT });
    await expect
      .poll(() => live.offsetOf(live.boxes.first()))
      .toBeLessThan(0.1);

    const view = (await page.locator("#player-container").boundingBox())!;
    const [x, y] = [view.x + view.width / 2, view.y + view.height / 4];
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + 80, y, { steps: 5 });
    await page.mouse.up();
    await (isMobile
      ? expect(autoZoomOf(frigateApp)).not.toBeChecked()
      : expect(autoZoomOf(frigateApp)).toHaveAccessibleName(
          "Zoom in on what moves",
        ));

    // it rolls out a little
    const place = () =>
      page.locator(".react-transform-component").evaluate(
        (element) =>
          new Promise<string>((resolve) => {
            const before = element.style.transform;
            window.setTimeout(() => {
              const { transform } = element.style;
              resolve(transform === before ? transform : "moving");
            }, 200);
          }),
      );
    await expect.poll(place).not.toBe("moving");
    const chosen = await place();
    await live.show({ box: LEFT });
    await expect
      .poll(() => live.leftOf(live.boxes.last()))
      .toBeCloseTo(LEFT[0]);
    expect(await place()).toBe(chosen);

    // until they want it back
    await autoZoomOf(frigateApp).click();
    await expect
      .poll(() => live.offsetOf(live.boxes.first()))
      .toBeLessThan(0.1);
  });

  test("who moves in by hand also sees where they are", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp);
    const map = page.getByTestId("zoom-map");
    await expect(map).toBeHidden();
    await zoomInOn(frigateApp, page.locator("#player-container"), [0.7, 0.5]);
    await expect(map).toBeInViewport({ ratio: 1 });
    const scale = await live.zoom();
    expect(scale).toBeGreaterThan(1.2);
    await expect(page.getByText(/^[\d.]+×$/)).toBeVisible();

    await map.click();
    await expect.poll(() => live.zoom()).toBe(1);
    await expect(map).toBeHidden();
  });

  test("the way back also works while the picture comes to rest", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    test.skip(!isMobile, "the picture comes to rest after two fingers");
    await page.clock.install();
    const live = await openLivePicture(frigateApp);
    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
    // this clock has a frame every 16 ms, and now is the time of one
    await page.clock.runFor(
      await page.evaluate(() => 16 - (performance.now() % 16)),
    );
    await zoomInOn(frigateApp, page.locator("#player-container"), [0.7, 0.5]);

    // it takes 200 ms, so the next frame is the last one
    await page.clock.runFor(192);
    await page.getByTestId("zoom-map").dispatchEvent("click");
    await page.clock.runFor(1000);
    expect(await live.zoom()).toBe(1);
  });

  test("follows only the one that was chosen", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const live = await openLivePicture(frigateApp);
    await live.show({ box: LEFT }, { box: RIGHT });
    await expect(live.boxes).toHaveCount(2);
    await live.boxes.first().click();

    const card = page.getByTestId("live-object-card");
    const follow = card.getByRole("button", { name: "Follow" });
    await follow.click();
    await expect(follow).toHaveAttribute("aria-pressed", "true");
    await expect
      .poll(() => live.offsetOf(live.boxes.first()))
      .toBeLessThan(0.1);
    await expect.poll(() => live.zoom()).toBeGreaterThan(1.5);

    await card.getByRole("button", { name: "Close" }).click();
    await expect.poll(() => live.zoom()).toBe(1);
  });

  test("remembers for each camera whether it's wanted", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    let live = await openLivePicture(frigateApp);
    await autoZoomOf(frigateApp).click();
    await live.show({ box: RIGHT });
    await expect.poll(() => live.zoom()).toBeGreaterThan(1.5);

    await page.goto("about:blank");
    live = await openLivePicture(frigateApp);
    await live.show({ box: LEFT });
    await expect.poll(() => live.zoom()).toBeGreaterThan(1.5);
  });

  test("jumps instead of gliding where movement isn't wanted", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await page.emulateMedia({ reducedMotion: "reduce" });
    const live = await openLivePicture(frigateApp);
    await autoZoomOf(frigateApp).click();
    await page.evaluate(() => {
      const seen = new Set<string>();
      const picture = document.querySelector<HTMLElement>(
        ".react-transform-component",
      )!;
      new MutationObserver(() => {
        // nobody sees a thousandth of a pixel
        const transform = picture.style.transform.replace(
          /\d+\.\d+/g,
          (value) => String(Math.round(Number(value) * 10) / 10),
        );

        // at first, the whole picture may still be put in its place
        if (!transform.endsWith("scale(1)")) {
          seen.add(transform);
        }
      }).observe(picture, { attributeFilter: ["style"] });
      Object.assign(window, { seen });
    });
    await live.show({ box: RIGHT });
    await expect
      .poll(() => live.offsetOf(live.boxes.first()))
      .toBeLessThan(0.1);
    expect(
      await page.evaluate(
        () => (window as unknown as { seen: Set<string> }).seen.size,
      ),
    ).toBe(1);
  });

  test("isn't offered where nothing is detected", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPage(frigateApp, "/#front_door", {
      config: { enabled: false, save: false },
    });
    await expect(page.getByRole("button", { name: "Back" })).toBeVisible();
    await expect(autoZoomOf(frigateApp)).toHaveCount(0);
  });

  test("is off while the camera's detection is", async ({ frigateApp }) => {
    const live = await openLivePicture(frigateApp);
    await expect(autoZoomOf(frigateApp)).toBeEnabled();
    frigateApp.ws.send("front_door/detect/state", "OFF");
    const { page } = frigateApp;
    await expect(
      frigateApp.isMobile
        ? autoZoomOf(frigateApp)
        : page.getByRole("button", {
            name: "Object detection is off for this camera",
          }),
    ).toBeDisabled();
    await expect(live.boxes).toHaveCount(0);
  });
});

test.describe("Escape closes one thing at a time @high", () => {
  test("first the card, then the page of the camera", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "phones have no keys");
    const { page } = frigateApp;
    await openPage(frigateApp, "/");
    const live = await openLivePicture(frigateApp);
    await live.show({ box: LEFT });
    await live.boxes.first().click();
    const card = page.getByTestId("live-object-card");
    await expect(card).toBeVisible();

    await page.keyboard.press("Escape");
    await expect(card).toBeHidden();
    await expect(page).toHaveURL(/#front_door$/);
    await page.keyboard.press("Escape");
    await expect(page).not.toHaveURL(/#front_door$/);
  });
});

test.describe("Choosing what's in view @high @mobile", () => {
  const scene: Scene = {
    view: { width: 1200, height: 800 },
    // there's a black bar above and below
    picture: { width: 1200, height: 600, left: 0, top: 100 },
    maxScale: 4,
  };
  const FRAME = 1000 / 60;

  /** What someone who walks from left to right does to the view. */
  function* walk(operator: CameraOperator, seconds: number) {
    for (let time = 0; time <= seconds * 1000; time += FRAME) {
      const x = 0.1 + (0.8 * time) / 1000 / seconds;
      const box: Box = [x - 0.02, 0.4, x + 0.02, 0.6];
      const shot = operator.next([{ id: 1, box }], scene, time);
      yield { time, x, box, shot, view: visibleBox(shot, scene) };
    }
  }

  test("keeps someone who walks by completely in view", () => {
    for (const { time, box, view, shot } of walk(new CameraOperator(), 10)) {
      expect(view[0]).toBeLessThanOrEqual(box[0]);
      expect(view[1]).toBeLessThanOrEqual(box[1]);
      expect(view[2]).toBeGreaterThanOrEqual(box[2]);
      expect(view[3]).toBeGreaterThanOrEqual(box[3]);

      if (time > 2000) {
        expect(shot.scale).toBeGreaterThan(2);
      }
    }
  });

  test("moves smoothly", () => {
    let last: { x: number; scale: number } | null = null;

    for (const { shot } of walk(new CameraOperator(), 10)) {
      if (last) {
        // as shares of the view and per frame
        expect(Math.abs(shot.x - last.x) * shot.scale).toBeLessThan(0.02);
        expect(Math.abs(shot.scale / last.scale - 1)).toBeLessThan(0.04);
      }

      last = shot;
    }
  });

  test("doesn't move for everything", () => {
    const operator = new CameraOperator();
    const box: Box = [0.5, 0.4, 0.54, 0.6];

    for (let time = 0; time < 8000; time += FRAME) {
      operator.next([{ id: 1, box }], scene, time);
    }

    const before = operator.next([{ id: 1, box }], scene, 8000);
    const moved: Box = [0.505, 0.41, 0.545, 0.61];

    for (let time = 8000 + FRAME; time < 12000; time += FRAME) {
      expect(operator.next([{ id: 1, box: moved }], scene, time)).toEqual(
        before,
      );
    }
  });

  test("never looks past the edges of the picture", () => {
    const operator = new CameraOperator();
    const corner: Box = [0.96, 0.8, 1, 1];

    for (let time = 0; time < 5000; time += FRAME) {
      const shot = operator.next([{ id: 1, box: corner }], scene, time);
      const { x, y } = placeOf(shot, scene);
      const right = x + 1200 * shot.scale;
      expect(x).toBeLessThanOrEqual(0.001);
      expect(right).toBeGreaterThanOrEqual(1199.999);

      // the black bars go once the picture is large enough
      if (600 * shot.scale > 800) {
        expect(y + 100 * shot.scale).toBeLessThanOrEqual(0.001);
        expect(y + 700 * shot.scale).toBeGreaterThanOrEqual(799.999);
      }
    }
  });

  test("shows the whole picture if there's something everywhere", () => {
    const operator = new CameraOperator();
    const subjects = [
      { id: 1, box: [0.02, 0.1, 0.06, 0.3] as Box },
      { id: 2, box: [0.9, 0.7, 0.96, 0.95] as Box },
    ];

    for (let time = 0; time < 3000; time += FRAME) {
      expect(operator.next(subjects, scene, time)).toEqual(WHOLE_PICTURE);
    }
  });

  test("knows what is shown at a place", () => {
    const shot = { x: 0.7, y: 0.3, scale: 2.5 };
    const { x, y, scale } = shotAt(placeOf(shot, scene), 2.5, scene);
    expect(x).toBeCloseTo(shot.x, 10);
    expect(y).toBeCloseTo(shot.y, 10);
    expect(scale).toBe(shot.scale);
  });

  test("parked cars are no reason to have a closer look", () => {
    const tracker = new ObjectTracker(() => ({
      minScore: 0.5,
      threshold: 0.7,
    }));
    const parked: Box = [0.1, 0.5, 0.2, 0.6];

    for (let i = 0; i <= 20; i++) {
      const x = 0.3 + i * 0.02;
      tracker.update(
        [
          { label: "car", score: 0.9, box: parked },
          { label: "car", score: 0.9, box: [x, 0.7, x + 0.1, 0.8] },
          { label: "person", score: 0.9, box: [0.8, 0.1, 0.84, 0.3] },
        ],
        i * 200,
      );
    }

    const found = tracker.at(4000).map((object) => ({
      left: object.box[0],
      isWorthIt: isWorthFollowing(object, 4000),
    }));
    expect(found).toHaveLength(3);
    expect(found[0]).toEqual({ left: expect.closeTo(0.1), isWorthIt: false });
    expect(found[1].isWorthIt).toBe(true);
    // people may start to move at any time
    expect(found[2]).toEqual({ left: expect.closeTo(0.8), isWorthIt: true });
  });

  test("keeps a number for someone who was hidden for a moment", () => {
    const tracker = new ObjectTracker(() => ({
      minScore: 0.5,
      threshold: 0.7,
    }));
    const ids = new Set<number>();

    for (let i = 0; i <= 40; i++) {
      const x = 0.1 + i * 0.01;
      const isHidden = i > 15 && i < 25;
      tracker.update(
        isHidden
          ? []
          : [{ label: "person", score: 0.9, box: [x, 0.4, x + 0.04, 0.6] }],
        i * 200,
      );
      tracker.at(i * 200).forEach(({ id }) => ids.add(id));
    }

    expect(ids.size).toBe(1);
  });
});

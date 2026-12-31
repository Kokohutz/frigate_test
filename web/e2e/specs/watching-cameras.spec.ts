/**
 * Who watches each camera: a part of the Detection tab of the System page. The server
 * can rest while nothing moves, or while a device follows what does.
 */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { chipOf, openPage } from "../helpers/device-detection";
import type {
  CameraWatching,
  DetectionWorkers,
  HelpingDevice,
} from "../../src/types/stats";

const TAB = "/system#detection";

const PHONE: HelpingDevice = {
  id: 7,
  page: "phone",
  user: "alex",
  is_rented: false,
  tracks: ["front_door"],
  kind: "gpu",
  vendor: "apple",
  browser: "Safari",
  system: "iOS",
  connected_at: 0,
  status: "ready",
  rate: 6,
  answers: 12,
  misses: 0,
  work_time: 8.4,
  answer_time: 31,
};

const AWAKE: CameraWatching = {
  state: "awake",
  device: null,
  interval: null,
  reason: "movement",
  cost: 16,
  awake_cost: 16,
  saves: 0,
};

const RESTING: CameraWatching = {
  ...AWAKE,
  ...{ state: "resting", interval: 1, reason: null },
  ...{ cost: 2, awake_cost: 10, saves: 8 },
};

const FOLLOWED: CameraWatching = {
  ...RESTING,
  ...{ state: "followed", interval: 2, device: PHONE.id },
  ...{ cost: 4, awake_cost: 20, saves: 16 },
};

/** The answer of the server, which can change while the page is open. */
class Watch {
  devices: HelpingDevice[] = [];
  cores: number | null = 4;

  constructor(public cameras: Record<string, CameraWatching>) {}

  /**
   * @param settings What is different in the settings of some cameras.
   */
  async open(
    app: FrigateApp,
    settings?: Record<string, object>,
    path: string = TAB,
  ) {
    const mock = (page: Page) =>
      page.route("**/api/browser_detection/devices", (route) => {
        const { cameras, devices, cores } = this;
        const json: DetectionWorkers = {
          ...{ server_rate: 3, cores, cameras, devices },
        };
        return route.fulfill({ json });
      });
    await openPage(app, path, { mock, cameras: settings });
    return app.page.getByTestId("saved-by-resting");
  }
}

test.describe("System — who watches each camera @medium @mobile", () => {
  test("tells who does, and what the server saves", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const watch = new Watch({
      front_door: FOLLOWED,
      backyard: RESTING,
      garage: AWAKE,
    });
    watch.devices = [PHONE];

    const saved = await watch.open(frigateApp);

    // 24 of the 400% of a core that the server has
    await expect(saved).toHaveText(
      "6.0%of the server's CPU time saved by resting, on average in the last minute",
    );
    const front = page.getByTestId("watching-front_door");
    await expect(front).toContainText("Front Door");
    await expect(front).toContainText("1.0% instead of 5.0%");
    await expect(front).toContainText(
      "Safari on iOS follows everything that moves. The server only checks one picture every 2 seconds.",
    );
    const back = page.getByTestId("watching-backyard");
    await expect(back).toContainText("0.5% instead of 2.5%");
    await expect(back).toContainText(
      "Nothing moves. The server only checks one picture a second.",
    );
    const garage = page.getByTestId("watching-garage");
    await expect(garage).toContainText(/Garage4\.0%Something moves/);
    await expect(garage).toContainText(
      "Something moves, so the server goes through every picture.",
    );

    // and it's told where all devices are listed
    await expect(
      page.getByText(
        "Follows what moves at Front Door, so the server can rest there.",
      ),
    ).toBeVisible();
  });

  test("the live view tells it in few words", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const watch = new Watch({
      front_door: AWAKE,
      backyard: { ...AWAKE, state: "off" },
      garage: AWAKE,
    });
    await watch.open(frigateApp, {}, "/");
    await chipOf(page).click();
    const details = page.getByRole("dialog");
    await expect(details).toContainText("The servergoes through every picture");

    watch.cameras.garage = FOLLOWED;
    await expect(details).toContainText("The serverrests at 1 of 2 cameras");
    watch.cameras.front_door = RESTING;
    await expect(details).toContainText("The serverrests at all 2 cameras");
    await expect(details).toBeInViewport({ ratio: 1 });

    await details.getByRole("link", { name: "rests at all" }).click();
    await expect(page.getByTestId("watching-garage")).toBeVisible();
  });

  test("notices when a device takes over", async ({ frigateApp }) => {
    const watch = new Watch({ front_door: AWAKE });
    const saved = await watch.open(frigateApp);
    const front = frigateApp.page.getByTestId("watching-front_door");

    await expect(saved).toHaveText(
      "No camera rests at the moment, so nothing is saved.",
    );
    await expect(front).toContainText("Something moves");

    // it has to prove first that it sees what the server sees
    watch.devices = [PHONE];
    await expect(front).toContainText(
      "The server goes through every picture, until it knows that Safari on iOS sees the same.",
    );

    watch.cameras = { front_door: FOLLOWED };
    await expect(front).toContainText("Safari on iOS follows everything");
    await expect(saved).toHaveText(/^4\.0%/);

    // it's gone, but was still there when the server last counted
    watch.devices = [];
    await expect(front).toContainText("A viewing device follows everything");
  });

  test("says what keeps the server from resting", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const watch = new Watch({ front_door: AWAKE });
    // it can't change any of this
    watch.devices = [{ ...PHONE, tracks: [] }];
    await watch.open(frigateApp);
    const front = page.getByTestId("watching-front_door");

    for (const [reason, text] of [
      [null, "The server goes through every picture."],
      ["viewer", "Somebody is shown pictures that the server makes"],
      ["autotracking", "it follows objects with its motor"],
      ["hardware", "its video is too large for the CPU"],
      ["arguments", "it uses its own ffmpeg arguments"],
      ["decoder", "Frigate wasn't able to decode the video itself"],
      ["keyframes", "complete ones (keyframes) don't come often enough"],
      ["setting", "resting is turned off"],
    ] as const) {
      watch.cameras = { front_door: { ...AWAKE, reason } };
      await expect(front).toContainText(text);
    }

    await front.getByRole("link", { name: "Change this" }).click();
    await expect(page).toHaveURL(/page=cameraDetect&camera=front_door/);
  });

  test("only tells numbers that are known", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const nothing = { cost: null, awake_cost: null, saves: null };
    const watch = new Watch({ front_door: { ...AWAKE, ...nothing } });
    watch.cores = null;
    const saved = await watch.open(frigateApp);
    const front = page.getByTestId("watching-front_door");

    // right after a start
    await expect(saved).toHaveText(/known about half a minute after a start/);
    await expect(front).toContainText("being measured");

    // since then, the server hasn't gone through every picture there
    watch.cores = 4;
    watch.cameras = {
      front_door: { ...RESTING, awake_cost: null, saves: null },
      backyard: AWAKE,
    };
    await expect(saved).toHaveText(/what that saves isn't known yet/);
    await expect(front).toContainText(/Front Door0\.5%Nothing moves/);
  });

  test("lists cameras as everywhere else", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const watch = new Watch({
      backyard: { ...AWAKE, ...{ state: "off", reason: null, cost: 0 } },
      front_door: RESTING,
      _replay_front_door: AWAKE,
    });
    await watch.open(frigateApp, {
      front_door: { ui: { order: 2 } },
      backyard: { ui: { order: 1 } },
    });

    const cameras = page.getByTestId(/^watching-/);
    await expect(cameras).toHaveCount(2);
    await expect(cameras.nth(0)).toHaveText("BackyardTurned off.");
    await expect(cameras.nth(1)).toContainText("Front Door");
  });

  test("has room for long names", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const watch = new Watch({ front_door: FOLLOWED, backyard: RESTING });
    watch.devices = [PHONE];
    await watch.open(frigateApp, {
      front_door: {
        friendly_name: "The camera at the gate behind the barn by the river",
      },
    });
    const front = page.getByTestId("watching-front_door");
    await expect(front).toContainText("1.0% instead of 5.0%");

    const { isCut, isTooWide } = await front.evaluate((element) => {
      const { right } = element.getBoundingClientRect();
      const numbers = [...element.querySelectorAll("p")].map((text) =>
        text.getBoundingClientRect(),
      );
      return {
        isCut: numbers.some((box) => box.right > right + 1),
        isTooWide: document.documentElement.scrollWidth > window.innerWidth,
      };
    });
    expect({ isCut, isTooWide }).toEqual({ isCut: false, isTooWide: false });
  });

  test("leaves it to the part above if the server doesn't answer", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await openPage(frigateApp, TAB, {
      mock: (page) =>
        page.route("**/api/browser_detection/devices", (route) =>
          route.fulfill({ status: 500 }),
        ),
    });

    await expect(
      page.getByText("The server doesn't tell who is detecting."),
    ).toBeVisible();
    await expect(page.getByText("Who watches each camera")).toHaveCount(0);
  });
});

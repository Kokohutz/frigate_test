/**
 * The way of the pictures from the cameras to people: what goes on at each station
 * right now, and along which of the lines between them something moves.
 */
import { expect, type FrigateApp, test } from "../fixtures/frigate-test";
import {
  type CameraActivityState,
  defaultCameraActivity,
} from "../fixtures/mock-data/camera-activity";
import { configFactory } from "../fixtures/mock-data/config";
import { blockedDetector } from "../fixtures/mock-data/notices";
import { type UserProfile, viewerProfile } from "../fixtures/mock-data/profile";
import { PLACEHOLDER_PNG } from "../helpers/api-mocker";
import { PROGRESS } from "../helpers/device-detection";
import {
  delivery,
  MessageServer,
  NOW,
  sent,
  TELEGRAM,
} from "../helpers/messages";
import { lostDisk, oneDisk, twoDisks } from "../helpers/second-disk";
import type { Notice } from "../../src/types/notice";
import type { SecondDiskStatus } from "../../src/types/secondDisk";
import type {
  CameraStorage,
  DetectionWorkers,
  HelpingDevice,
  RestStats,
  SecondLookProgress,
} from "../../src/types/stats";

const HOUR = 3600;
const DAY = 24 * HOUR;

const TABLET: HelpingDevice = {
  id: 1,
  page: "tablet",
  user: "alex",
  kind: "gpu",
  vendor: "apple",
  browser: "Safari",
  system: "iPadOS",
  connected_at: 0,
  status: "ready",
  rate: 6,
  answers: 1234,
  misses: 0,
  work_time: 8.4,
  is_rented: false,
  tracks: [],
  answer_time: 31,
};

const RESTING: RestStats = {
  obstacle: null,
  resting: true,
  rested_pct: 90,
  keyframe_interval: 1,
  awake_cpu: 5,
  resting_cpu: 1,
};

const RUN: SecondLookProgress["kaggle"]["run"] = {
  step: "look",
  started_at: NOW - HOUR,
  recordings: 300,
  pictures: 2000,
  size: 100,
  max_size: 500,
  dataset: null,
  script: null,
};

const PERSON = { id: "somebody", camera: "front_door", label: "person" };

/** Long enough for the page to ask the server again. */
const SOON = { timeout: 10_000 };

/** With a broker for MQTT, but without any messenger. */
const MQTT = { mqtt: { enabled: true, host: "broker" } };

type Stats = NonNullable<
  NonNullable<Parameters<FrigateApp["installDefaults"]>[0]>["stats"]
>;

/** What the server knows. Whatever is null can't be told at the moment. */
class Home {
  workers: Pick<DetectionWorkers, "server_rate" | "devices"> | null = {
    ...{ server_rate: 0, devices: [] },
  };
  disks: SecondDiskStatus | null = oneDisk();
  secondLook: SecondLookProgress | null = PROGRESS;
  storage: CameraStorage = {
    front_door: { bandwidth: 1024, usage: 2048, usage_percent: 50 },
    backyard: { bandwidth: 512, usage: 2048, usage_percent: 50 },
  };
  summary: Record<string, number | null> = {
    total_alert: 3,
    total_detection: 1200,
  };
  events: object[] = [
    { ...PERSON, id: "newest", sub_label: "sam", start_time: NOW - 60 },
    { id: "older", camera: "backyard", label: "car", start_time: NOW - HOUR },
  ];

  notices: Notice[] = [];

  constructor(
    readonly messages = new MessageServer(),
    readonly stats: Stats = {},
  ) {}

  async open(app: FrigateApp, profile?: UserProfile) {
    const { page } = app;
    await page.clock.setFixedTime(NOW * 1000);
    const { stats, notices } = this;
    await app.installDefaults({ stats, notices, profile });
    await this.messages.install(page);
    const answers = {
      "browser_detection/devices": () => this.workers,
      "recordings/storage": () => this.storage,
      "review/summary?**": () => ({ last24Hours: this.summary }),
      "events?**": () => this.events,
      second_disk: () => this.disks,
      second_look: () => this.secondLook,
    };

    for (const [path, getAnswer] of Object.entries(answers)) {
      await page.route(`**/api/${path}`, (route) => {
        const json = getAnswer();
        return route.fulfill(json === null ? { status: 500 } : { json });
      });
    }

    await page.route("**/clips/messages/**", (route) =>
      route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
    );
    await app.goto("/pipeline");
    return new PipelinePage(app);
  }
}

class PipelinePage {
  private readonly activity: Record<string, CameraActivityState> = {};

  constructor(private readonly app: FrigateApp) {}

  station(name: string) {
    return this.app.page.getByRole("region", { name, exact: true });
  }

  camera(name: string) {
    return this.station("Cameras").locator("li").filter({ hasText: name });
  }

  way(name: string) {
    return this.app.page.getByTestId(`way-${name}`);
  }

  async expectFlows(flows: Record<string, string>) {
    for (const [name, flow] of Object.entries(flows)) {
      await expect(this.way(name)).toHaveAttribute("data-flow", flow, SOON);
    }
  }

  /** Switches something off, and leaves it like that. */
  turnOff(what: "enabled" | "detect" | "record", cameras: string[]) {
    for (const camera of cameras) {
      this.activity[camera] ??= defaultCameraActivity();
      this.activity[camera].config[what] = false;
    }

    this.app.ws.sendCameraActivity(this.activity);
  }

  /** Somebody or something is seen by a camera, or isn't any more. */
  tell(
    type: "new" | "update" | "end",
    changes: Partial<typeof PERSON> & { stationary?: boolean } = {},
  ) {
    const object = { ...PERSON, stationary: false, ...changes };
    this.app.ws.sendEvent({ type, before: object, after: object });
  }
}

test.describe("The pipeline @medium @mobile", () => {
  test("leads from the cameras to people", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const pipeline = await new Home().open(frigateApp);
    await expect(page).toHaveTitle("Pipeline - Frigate");
    await expect(pipeline.station("Second look")).toContainText("missed live");

    const placeOf = async (name: string) =>
      (await pipeline.station(name).boundingBox())!;
    const cameras = await placeOf("Cameras");
    const detection = await placeOf("Detection");
    const found = await placeOf("What was found");
    const messages = await placeOf("Messages");
    const recordings = await placeOf("Recordings");
    const secondLook = await placeOf("Second look");
    const isInOrder = (values: number[]) =>
      values.every((value, i) => i === 0 || value > values[i - 1]);

    if (isMobile) {
      const all = [
        ...[cameras, detection, found, messages, recordings, secondLook],
      ];
      expect(isInOrder(all.map(({ y }) => y))).toBe(true);
      // they don't come from the messages above them
      await expect(pipeline.way("toRecordings")).toHaveText(
        "Also from the cameras",
      );
      await expect(pipeline.way("toFoundAgain")).toHaveCount(0);
    } else {
      const upper = [cameras, detection, found, messages];
      expect(isInOrder(upper.map(({ x }) => x))).toBe(true);
      expect(isInOrder([detection.y, recordings.y])).toBe(true);
      expect(recordings.x).toBe(detection.x);
      expect(secondLook.x).toBe(found.x);
      await expect(pipeline.way("toRecordings")).toHaveText("");
      await expect(pipeline.way("toFoundAgain")).toBeVisible();
    }
  });

  test("leads to the pages with all about it", async ({ frigateApp }) => {
    const pipeline = await new Home().open(frigateApp);

    for (const [name, address, settings, settingsPage] of [
      ["Cameras", "/", "Camera settings", "cameraManagement"],
      [
        ...["Detection", "/system#detection", "Settings for detection models"],
        "systemDetectorsAndModel",
      ],
      ["What was found", "/review", "Settings for objects", "globalObjects"],
      [
        ...["Messages", "/settings?page=messages", "Settings for messages"],
        "messages",
      ],
      [
        ...["Recordings", "/system#storage", "Settings for recording"],
        "globalRecording",
      ],
      [
        ...["Second look", "/system#detection", "Settings for the second look"],
        "systemSecondLook",
      ],
    ]) {
      const station = pipeline.station(name);
      await expect(
        station.getByRole("heading").getByRole("link", { name, exact: true }),
      ).toHaveAttribute("href", address);
      await expect(
        station.getByRole("link", { name: settings, exact: true }),
      ).toHaveAttribute("href", `/settings?page=${settingsPage}`);
    }
  });

  test("moves only where something goes along", async ({ frigateApp }) => {
    const home = new Home(new MessageServer({}, MQTT), {
      service: { mqtt_connected: true },
    });
    const pipeline = await home.open(frigateApp);
    const quiet = {
      ...{ toDetection: "still", toFound: "still", toMessages: "still" },
      ...{ toRecordings: "moving", toSecondLook: "still" },
    };
    await pipeline.expectFlows(quiet);

    // somebody comes
    home.workers = { server_rate: 15, devices: [] };
    pipeline.tell("new");
    await pipeline.expectFlows({
      ...quiet,
      ...{ toDetection: "moving", toFound: "moving", toMessages: "moving" },
    });

    // and goes, and a parked car is no news
    home.workers = { server_rate: 0, devices: [] };
    pipeline.tell("new", { id: "car", label: "car", stationary: true });
    pipeline.tell("end");
    await pipeline.expectFlows(quiet);
  });

  test("lets the dots go along the whole line", async ({ frigateApp }) => {
    const home = new Home();
    home.workers = { server_rate: 15, devices: [] };
    home.secondLook = {
      ...PROGRESS,
      kaggle: { ...PROGRESS.kaggle, run: RUN },
    };
    const pipeline = await home.open(frigateApp);
    await pipeline.expectFlows({
      ...{ toDetection: "moving", toRecordings: "moving" },
      ...{ toSecondLook: "moving" },
    });

    for (const name of ["toDetection", "toRecordings", "toSecondLook"]) {
      const [atStart, atEnd] = await pipeline
        .way(name)
        .locator(".animate-travel")
        .first()
        .evaluate((dot) => {
          const line = dot.parentElement!.getBoundingClientRect();
          const [animation] = dot.getAnimations();
          animation.pause();
          const measure = (time: number) => {
            animation.currentTime = time;
            const { top, left, right, bottom } = dot.getBoundingClientRect();
            return { top, left, right, bottom };
          };
          const start = measure(0);
          const { duration } = animation.effect!.getComputedTiming();
          const end = measure(Number(duration) - 1);
          return [
            Math.hypot(start.left - line.left, start.top - line.top),
            Math.hypot(end.right - line.right, end.bottom - line.bottom),
          ];
        });
      expect(atStart).toBeLessThan(1);
      expect(atEnd).toBeLessThan(1);
    }
  });

  test("shows what's turned off", async ({ frigateApp }) => {
    const home = new Home(new MessageServer({}, { mqtt: { enabled: false } }));
    home.secondLook = { ...PROGRESS, enabled: false };
    const pipeline = await home.open(frigateApp);
    await pipeline.expectFlows({ toDetection: "still", toMessages: "off" });
    pipeline.turnOff("detect", ["front_door", "backyard", "garage"]);
    pipeline.turnOff("record", ["front_door", "backyard", "garage"]);
    await pipeline.expectFlows({
      ...{ toDetection: "off", toFound: "off", toMessages: "off" },
      ...{ toRecordings: "off", toSecondLook: "off" },
    });
    await expect(pipeline.station("Detection")).toContainText(
      "It's turned off for all cameras, so nothing can be found.",
    );
    const recordings = pipeline.station("Recordings");
    await expect(recordings).toContainText(
      "Recording is turned off for all cameras.",
    );
    await expect(
      recordings.getByRole("link", { name: "Turn it on" }),
    ).toHaveAttribute("href", "/settings?page=globalRecording");
    await expect(
      pipeline.station("Second look").getByRole("link", { name: "Turn it on" }),
    ).toHaveAttribute("href", "/settings?page=systemSecondLook");
  });

  test("tells what the cameras see", async ({ frigateApp }) => {
    const { page, ws } = frigateApp;
    const pipeline = await new Home(new MessageServer(), {
      cameras: { backyard: { rest: RESTING } },
    }).open(frigateApp);
    const frontDoor = pipeline.camera("Front Door");
    await expect(frontDoor).toContainText("Nothing moves");
    await expect(frontDoor.locator("img")).toHaveAttribute(
      "src",
      /front_door\/latest\.jpg/,
    );
    await expect(pipeline.camera("Backyard")).toContainText(
      "Rests, as nothing moves",
    );

    pipeline.tell("new");
    pipeline.tell("new", { id: "another" });
    pipeline.tell("new", { id: "a car", label: "car" });
    await expect(frontDoor).toContainText("Car and 2 × Person");
    pipeline.tell("end", { id: "another" });
    pipeline.tell("end", { id: "a car" });
    await expect(frontDoor).not.toContainText("Car");
    await expect(frontDoor).toContainText("Person");

    ws.send("backyard/motion", "ON");
    await expect(pipeline.camera("Backyard")).toContainText("Something moves");
    pipeline.turnOff("enabled", ["backyard"]);
    await expect(pipeline.camera("Backyard")).toContainText("Turned off");
    await expect(pipeline.camera("Backyard").locator("img")).toHaveCount(0);

    await frontDoor.getByRole("link").click();
    await expect(page).toHaveURL(/\/#front_door$/);
  });

  test("says which camera sends no picture", async ({ frigateApp }) => {
    const pipeline = await new Home(new MessageServer(), {
      cameras: { garage: { camera_fps: 0 } },
    }).open(frigateApp);
    await expect(pipeline.camera("Garage")).toContainText("Sends no picture");
    await expect(pipeline.camera("Garage").locator("img")).toHaveCount(0);

    const trouble = pipeline.station("Cameras").getByTestId("trouble");
    await expect(trouble).toContainText(
      "Garage sends no picture. Check its power and its connection.",
    );
    await expect(
      trouble.getByRole("link", { name: "Check the stream" }),
    ).toHaveAttribute("href", "/settings?page=cameraFfmpeg&camera=garage");
    // the others still do
    await pipeline.expectFlows({
      toDetection: "still",
      toRecordings: "moving",
    });
  });

  test("shows where the way ends if no camera works", async ({
    frigateApp,
  }) => {
    const nothing = { camera_fps: 0 };
    const pipeline = await new Home(new MessageServer(), {
      cameras: { front_door: nothing, backyard: nothing, garage: nothing },
    }).open(frigateApp);
    await expect(pipeline.station("Cameras")).toContainText(
      "3 cameras send no picture.",
    );
    await pipeline.expectFlows({
      ...{ toDetection: "broken", toRecordings: "broken", toFound: "still" },
    });
  });

  test("shows more cameras when it's told to", async ({ frigateApp }) => {
    const { front_door } = configFactory().cameras;
    const cameras = Object.fromEntries(
      Array.from({ length: 7 }, (_, i) => [
        `gate_${i}`,
        { ...front_door, name: `gate_${i}`, ui: { order: 10 + i } },
      ]),
    );
    const pipeline = await new Home(new MessageServer({}, { cameras })).open(
      frigateApp,
    );
    const station = pipeline.station("Cameras");
    await expect(station.locator("li")).toHaveCount(8);
    await station.getByRole("button", { name: "Show all 10" }).click();
    await expect(station.locator("li")).toHaveCount(10);
    await station.getByRole("button", { name: "Show fewer" }).click();
    await expect(station.locator("li")).toHaveCount(8);
  });

  test("begins with the first camera", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.addInitScript(() =>
      localStorage.setItem("frigate-setup-dismissed", "true"),
    );
    const home = new Home();
    home.events = [];
    const pipeline = await home.open(frigateApp);
    await page.route("**/api/config", (route) =>
      route.fulfill({ json: { ...configFactory(), cameras: {} } }),
    );
    await page.reload();
    const station = pipeline.station("Cameras");
    await expect(station).toContainText("There's no camera yet.");
    await expect(
      station.getByRole("link", { name: "Add a camera" }),
    ).toHaveAttribute("href", "/settings?page=cameraManagement");
    await expect(pipeline.station("What was found")).toContainText(
      "Nothing yet.",
    );
    await expect(pipeline.station("Recordings")).not.toContainText(
      "turned off",
    );
  });

  test("tells who detects", async ({ frigateApp }) => {
    const home = new Home(new MessageServer(), {
      detectors: { cpu: { inference_speed: 7.25 } },
    });
    home.workers = {
      server_rate: 12,
      devices: [TABLET, { ...TABLET, id: 2, page: "phone", rate: 2 }],
    };
    const detection = (await home.open(frigateApp)).station("Detection");
    await expect(detection).toContainText(
      "20pictures a second are searched for objects",
    );
    await expect(detection).toContainText(
      "Viewing devices take over 40% of the work.",
    );
    const rows = detection.getByRole("listitem");
    await expect(rows.filter({ hasText: "Server" })).toHaveText(
      /7\.3 ms each.*12\/s/,
    );
    await expect(rows.filter({ hasText: "2 viewing devices" })).toContainText(
      "8/s",
    );
    await expect(rows.filter({ hasText: "Car" })).toHaveCount(1);
    await expect(detection.getByTestId("trouble")).toHaveCount(0);
  });

  test("says so if the server can't keep up", async ({ frigateApp }) => {
    const pipeline = await new Home(new MessageServer(), {
      cameras: { front_door: { skipped_pct: 30 } },
    }).open(frigateApp);
    const trouble = pipeline.station("Detection").getByTestId("trouble");
    await expect(trouble).toContainText("Front Door");
    await expect(trouble).toContainText("30%");
    await expect(
      trouble.getByRole("link", { name: "Save CPU" }),
    ).toHaveAttribute("href", "/system#tuneUp");
  });

  test("says so if local mode keeps the pictures from a detector", async ({
    frigateApp,
  }) => {
    const detector = "zmq:tcp://gpu.example.com:5555";
    const home = new Home(new MessageServer(), {
      detectors: { cpu: { inference_speed: 0 } },
    });
    home.notices = [blockedDetector(detector)];
    const detection = (await home.open(frigateApp)).station("Detection");
    await expect(detection).toContainText(
      "0pictures a second are searched for objects",
    );
    await expect(detection).not.toContainText("Nothing moves");
    await expect(detection).not.toContainText("ms each");
    const trouble = detection.getByTestId("trouble");
    await expect(trouble).toContainText(
      `Detector ${detector} isn't in your network, so it gets no pictures while local mode is on.`,
    );
    await expect(
      trouble.getByRole("link", { name: "Local mode" }),
    ).toHaveAttribute("href", /page=localMode$/);
  });

  test("shows what was found", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const pipeline = await new Home(
      new MessageServer({}, { face_recognition: { enabled: true } }),
    ).open(frigateApp);
    const found = pipeline.station("What was found");
    await expect(found).toContainText("3alerts");
    await expect(found).toContainText("1,200detections");
    await expect(
      found.getByRole("img", { name: "Sam at Front Door" }),
    ).toBeVisible();
    await expect(found).toContainText("1m ago");
    await expect(
      found.getByRole("link", { name: "Car at Backyard" }),
    ).toHaveAttribute("href", "/explore?event_id=older");

    // what's done with it, and what could be
    await expect(
      found.getByRole("link", { name: "Who people are", exact: true }),
    ).toHaveAttribute("href", "/settings?page=recognition");
    await expect(
      found.getByRole("link", { name: "Packages left or taken (off)" }),
    ).toHaveAttribute("href", "/settings?page=globalPackages");
    await found.getByRole("link", { name: "License plates (off)" }).click();
    await expect(page).toHaveURL(/\/settings/);
    await expect(
      page.getByRole("radio", { name: "Open devices and Modal" }),
    ).toBeChecked();
  });

  test("counts nothing on a quiet day", async ({ frigateApp }) => {
    const home = new Home(new MessageServer());
    // the sum of nothing, as the database puts it
    home.summary = { total_alert: null, total_detection: null };
    const found = (await home.open(frigateApp)).station("What was found");
    await expect(found).toContainText("0alerts");
    await expect(found).toContainText("0detections");
  });

  test("shows who hears about it", async ({ frigateApp }) => {
    const server = new MessageServer(
      { rules: [{ name: "Person at night" }], channels: TELEGRAM },
      MQTT,
    );
    server.channels.telegram = { last_sent: NOW - HOUR };
    server.status.messages = [
      sent({ text: "Person at Front Door, 13:00" }),
      sent({ id: "2-abc", title: "Problem with Frigate", page: "" }),
    ];
    const pipeline = await new Home(server, {
      service: { mqtt_connected: true },
    }).open(frigateApp);
    const messages = pipeline.station("Messages");
    const rows = messages.getByRole("listitem");
    await expect(rows.filter({ hasText: "Telegram" })).toContainText(
      "Sent 11:00",
    );
    await expect(rows.filter({ hasText: "MQTT" })).toContainText("Connected");
    await expect(rows.filter({ hasText: "Discord" })).toHaveCount(0);
    await expect(
      messages.getByRole("link", { name: "Person at night" }),
    ).toHaveAttribute("href", /^\/moment\?camera=front_door/);
    await expect(messages).toContainText("Problem with Frigate");
    await expect(messages.getByTestId("trouble")).toHaveCount(0);

    // a message is sent while somebody looks
    await pipeline.expectFlows({ toMessages: "still" });
    server.channels.telegram = { last_sent: NOW };
    await pipeline.expectFlows({ toMessages: "moving" });
  });

  test("says who doesn't hear about it", async ({ frigateApp }) => {
    const server = new MessageServer(
      { rules: [{ name: "Person at night" }], channels: TELEGRAM },
      MQTT,
    );
    server.channels.telegram = {
      waiting: 2,
      problem: {
        ...{ since: NOW - HOUR, trouble: "unreachable" },
        ...{ detail: "", is_final: false },
      },
    };
    server.status.messages = [
      sent({ deliveries: [delivery("telegram", { state: "waiting" })] }),
    ];
    const pipeline = await new Home(server, {
      service: { mqtt_connected: false },
    }).open(frigateApp);
    const rows = pipeline.station("Messages").getByRole("listitem");
    await expect(rows.filter({ hasText: "Telegram" })).toContainText(
      "Doesn't get through",
    );
    const mqtt = rows.filter({ hasText: "MQTT" });
    await expect(mqtt).toContainText("Not connected");
    await expect(
      mqtt.getByRole("link", { name: "Check the settings" }),
    ).toHaveAttribute("href", "/settings?page=systemMqtt");
    await pipeline.expectFlows({ toMessages: "broken" });
  });

  test("says what local mode blocks", async ({ frigateApp }) => {
    const server = new MessageServer(
      { rules: [{ name: "Person at night" }], channels: TELEGRAM },
      { ...MQTT, local_mode: true },
    );
    server.channels.telegram = { is_blocked: true, last_sent: NOW - HOUR };
    const home = new Home(server, { service: { mqtt_connected: null } });
    const pipeline = await home.open(frigateApp);
    const rows = pipeline.station("Messages").getByRole("listitem");

    for (const name of ["Telegram", "MQTT"]) {
      const row = rows.filter({ hasText: name });
      await expect(row).toContainText("Blocked by local mode");
      // somebody wanted that, so it's nothing to worry about
      await expect(row.locator("svg")).toHaveCount(1);
    }

    // somebody comes, but that isn't told anywhere
    pipeline.tell("new");
    await pipeline.expectFlows({ toFound: "moving", toMessages: "off" });
  });

  test("offers to send messages", async ({ frigateApp }) => {
    const server = new MessageServer();
    const pipeline = await new Home(server).open(frigateApp);
    const messages = pipeline.station("Messages");
    await expect(
      messages.getByRole("link", { name: "Set up messages" }),
    ).toHaveAttribute("href", "/settings?page=messages");

    // the next step
    server.settings.channels.telegram = {
      ...{ bot_token: "a-token", chat_id: "4711" },
    };
    await expect(messages).toContainText("There's no rule yet", SOON);
    await expect(messages).toContainText("Ready");

    server.status = { is_paused: true, paused_until: NOW + 2 * HOUR };
    await expect(messages).toContainText("Paused until 14:00", SOON);
  });

  test("shows what's kept", async ({ frigateApp }) => {
    const pipeline = await new Home().open(frigateApp);
    const recordings = pipeline.station("Recordings");
    await expect(recordings).toContainText("1.5 GiBan hour");
    await expect(recordings).toContainText("150 GiB");
    await expect(recordings).toContainText("70 GiB free");
    await expect(recordings).toContainText("Oldest recording");
    await expect(recordings).not.toContainText("First disk");
    await expect(recordings).not.toContainText("Not recorded");

    pipeline.turnOff("record", ["garage"]);
    await expect(recordings).toContainText("Not recordedGarage");
    pipeline.turnOff("record", ["backyard"]);
    await expect(recordings).toContainText("Not recordedBackyard and Garage");
    // that may well be on purpose
    await expect(recordings.getByTestId("trouble")).toHaveCount(0);

    pipeline.turnOff("detect", ["garage"]);
    await expect(pipeline.station("Detection")).toContainText(
      "Not searchedGarage",
    );
  });

  test("shows both disks", async ({ frigateApp }) => {
    const home = new Home();
    home.disks = twoDisks({ are_both_full: true });
    const pipeline = await home.open(frigateApp);
    const recordings = pipeline.station("Recordings");
    await expect(recordings).toContainText("First disk, 150 GiB");
    await expect(recordings).toContainText("Second disk, 800 GiB");
    await expect(recordings.getByTestId("trouble")).toContainText(
      "Both disks are full, so the oldest recordings are deleted",
    );

    home.disks = lostDisk();
    await frigateApp.page.reload();
    const trouble = recordings.getByTestId("trouble");
    await expect(trouble).toContainText("The second disk isn't there.");
    await expect(
      trouble.getByRole("link", { name: "See what to do" }),
    ).toHaveAttribute("href", "/settings?page=globalSecondDisk");
  });

  test("tells who takes the second look", async ({ frigateApp }) => {
    const home = new Home();
    const pipeline = await home.open(frigateApp);
    const secondLook = pipeline.station("Second look");
    await expect(secondLook).toContainText(
      "3objects were missed live and are saved now",
    );
    await expect(secondLook).toContainText(
      "1,240 of 2,000 recordings with motion are checked",
    );
    await expect(secondLook).toContainText(
      "Nobody is checking recordings at the moment.",
    );
    await expect(
      secondLook.getByRole("link", { name: "Check now" }),
    ).toHaveAttribute("href", "/system#detection");

    // a page that was closed is still listed for a while
    const job = { camera: "backyard", start_time: NOW - DAY, end_time: NOW };
    home.workers = { server_rate: 0, devices: [TABLET] };
    home.secondLook = {
      ...PROGRESS,
      total_found: 4,
      active: [
        { ...job, page: "tablet" },
        { ...job, page: "closed" },
      ],
    };
    await expect(secondLook).toContainText(
      "1 device is checking recordings.",
      SOON,
    );
    await expect(secondLook).not.toContainText("Nobody");
    await pipeline.expectFlows({ toSecondLook: "moving" });

    if (!frigateApp.isMobile) {
      await pipeline.expectFlows({ toFoundAgain: "moving" });
    }

    home.secondLook = {
      ...PROGRESS,
      kaggle: {
        ...PROGRESS.kaggle,
        ...{ enabled: true, is_ready: true, next_start: NOW + HOUR },
      },
    };
    await expect(secondLook).toContainText("Next run at Kaggle: 13:00", SOON);
  });

  test("says so if the server doesn't answer", async ({ frigateApp }) => {
    const home = new Home();
    home.workers = null;
    home.disks = null;
    home.secondLook = null;
    const pipeline = await home.open(frigateApp);

    for (const name of ["Detection", "Recordings", "Second look"]) {
      await expect(pipeline.station(name).getByTestId("trouble")).toContainText(
        "The server doesn't answer. Is it running?",
      );
    }
  });

  test("keeps still for people who want that", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.emulateMedia({ reducedMotion: "reduce" });
    const pipeline = await new Home().open(frigateApp);
    await pipeline.expectFlows({ toRecordings: "moving" });
    const dots = pipeline.way("toRecordings").locator(".animate-travel");
    await expect(dots).toHaveCount(2);
    await expect(dots.first()).toBeHidden();
  });

  test("is in the menu", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    await new Home().open(frigateApp);

    if (isMobile) {
      await page.goto("/review");
      await page.getByRole("button", { name: "Settings" }).last().click();
      await page.getByRole("link", { name: "Pipeline" }).click();
    } else {
      await page.goto("/review");
      await page.getByRole("link", { name: "Pipeline" }).first().click();
    }

    await expect(page).toHaveURL(/\/pipeline$/);
    await expect(
      page.getByRole("heading", { name: "Pipeline", exact: true }),
    ).toBeVisible();
  });

  test("is only for admins", async ({ frigateApp }) => {
    await new Home().open(frigateApp, viewerProfile());
    await expect(frigateApp.page).toHaveURL(/\/unauthorized$/);
  });
});

/**
 * Stand-ins for the parts of detection on viewing devices that need special hardware
 * or a server.
 */
import type { Page, WebSocketRoute } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import { viewerProfile } from "../fixtures/mock-data/profile";
import type { Box } from "../../src/lib/browser-detection/boxes";
import type { SecondLookProgress } from "../../src/types/stats";

export const TENSOR = { shape_offset: 0, scale: 1, zero: 0 };
export const MODELS = {
  gpu: {
    id: "gpu-model",
    sizes: [
      { file: "strongest.onnx", width: 640, height: 384, work: 34 },
      { file: "strong.onnx", width: 640, height: 384, work: 15 },
      { file: "medium.onnx", width: 640, height: 384, work: 4.3 },
      { file: "light.onnx", width: 512, height: 288, work: 2.6 },
    ].map((size) => ({
      ...size,
      half_file: "",
      check: {},
      max_deviation: 0.1,
    })),
    labels: { 0: "person" },
  },
  cpu: {
    id: "cpu-model",
    file: "cpu.tflite",
    input: TENSOR,
    boxes: TENSOR,
    scores: TENSOR,
    classes: 91,
    labels: { 0: "person" },
  },
};

/**
 * For workers that stand in for the real one: lets them answer like it, if they know
 * everything that there is to find in the picture. What is "isTiny" can only be found by
 * looking at a part of it.
 */
export const ANSWER = `
  function within(objects, [left, top, right, bottom]) {
    const [width, height] = [right - left, bottom - top];
    const inside = (side) => Math.min(1, Math.max(0, side));

    return objects
      .map(({ box, ...object }) => ({
        ...object,
        box: [
          inside((box[0] - left) / width),
          inside((box[1] - top) / height),
          inside((box[2] - left) / width),
          inside((box[3] - top) / height),
        ],
      }))
      .filter(({ box }) => box[2] > box[0] && box[3] > box[1]);
  }

  /** What it was asked to look at, for the tests. */
  self.requests = [];

  function answer({ id, area, closeUps = [] }, objects, more) {
    self.requests.push({ isPartial: area === null, closeUps });
    self.postMessage({
      type: "detected",
      id,
      detections: area === null ? [] : objects.filter(({ isTiny }) => !isTiny),
      closeUps: closeUps.map((part) => within(objects, part)),
      ...more,
    });
  }
`;

/** What such a worker was asked to look at. */
export type LookRequest = { isPartial: boolean; closeUps: Box[] };

/** @param times How many milliseconds a look takes with each of the models */
export const makeWorker = (times: Record<string, number> = {}) => `
  let runTime = 8;
  self.onmessage = ({ data }) => {
    if (data.type === "load") {
      const { width, height } = data.model;
      const device =
        data.device === "gpu"
          ? { kind: "gpu", vendor: "apple", half: true, size: { width, height } }
          : { kind: "cpu", vendor: null, half: false, size: null };
      runTime = ${JSON.stringify(times)}[data.model.file] ?? 8;
      self.postMessage({ type: "loaded", device });
    } else {
      const detections = [
        { label: "person", score: 0.912345, box: [0.1, 0.2, 0.3, 0.6] },
      ];
      const closeUps = (data.closeUps ?? []).map(() => []);
      self.postMessage({
        type: "detected",
        id: data.id,
        detections,
        closeUps,
        runTime: runTime * (1 + closeUps.length),
      });
    }
  };
`;
export const WORKER = makeWorker();
export const BROKEN_WORKER = `
  self.onmessage = () =>
    self.postMessage({ type: "load-failed", failure: "load", message: "No model" });
`;

/** How far the second look at recordings has got. */
export const PROGRESS: SecondLookProgress = {
  enabled: true,
  devices_enabled: true,
  days: 7,
  cameras: {
    front_door: { done: 1200, total: 1500 },
    backyard: { done: 40, total: 500 },
  },
  active: [],
  total_found: 3,
  kaggle: {
    enabled: false,
    is_ready: false,
    is_starting: false,
    is_stopping: false,
    next_start: null,
    run: null,
    report: null,
    leftovers: [],
  },
};

type Message = { type: string; id?: number; [key: string]: unknown };

/** Plays frigate/browser_detection/hub.py. */
export class FakeHub {
  messages: Message[] = [];
  connections = 0;
  isConnected = false;
  private socket: WebSocketRoute | null = null;

  async install(page: Page) {
    await page.routeWebSocket("**/api/browser_detection/work", (socket) => {
      this.connections++;
      this.isConnected = true;
      this.socket = socket;
      socket.onMessage((text) => {
        this.messages.push(JSON.parse(text.toString()));
      });
      socket.onClose((code, reason) => {
        this.isConnected = false;
        void socket.close({ code, reason });
      });
    });
  }

  /** Ask for a look at a picture, which the stand-in doesn't even open. */
  ask(id: number, milliseconds = 60_000) {
    const header = Buffer.alloc(8);
    header.writeUInt32LE(id, 0);
    header.writeUInt16LE(milliseconds, 4);
    header.writeUInt8(102, 6);
    this.socket!.send(Buffer.concat([header, Buffer.from("a picture")]));
  }

  /** Ask for everything that is tracked in the live view of these cameras. */
  track(...cameras: string[]) {
    this.socket!.send(JSON.stringify({ type: "track", cameras }));
  }

  hangUp() {
    this.isConnected = false;
    return this.socket!.close({ code: 1012 });
  }

  answerTo(id: number) {
    return this.messages.find((message) => message.id === id);
  }
}

export type Setup = {
  config?: { enabled: boolean; save: boolean; on_server?: boolean };
  /** What is different in the settings of some cameras. */
  cameras?: Record<string, object>;
  /** Further settings of the server. */
  settings?: Record<string, unknown>;
  isLocal?: boolean;
  isViewer?: boolean;
  models?: typeof MODELS | null;
  worker?: string;
  /** Hears what this device tells the server while it looks. */
  hub?: FakeHub;
  /** Further mocks, which go before the default ones. */
  mock?: (page: Page) => Promise<unknown>;
};

export async function openPage(
  app: FrigateApp,
  path: string,
  {
    config = { enabled: true, save: true },
    cameras = {},
    settings = {},
    isLocal = false,
    isViewer = false,
    models = MODELS,
    worker = WORKER,
    hub = new FakeHub(),
    mock,
  }: Setup = {},
) {
  const { page } = app;
  await app.installDefaults({
    config: {
      browser_detection: config,
      local_mode: isLocal,
      cameras,
      ...settings,
    },
    ...(isViewer ? { profile: viewerProfile() } : {}),
  });
  await hub.install(page);
  await mock?.(page);
  await installDetector(page, worker, models);
  await app.goto(path);
  return hub;
}

/** Let the page believe that this device can look for objects. */
export async function installDetector(
  page: Page,
  worker: string,
  models: typeof MODELS | null = MODELS,
) {
  await page.route("**/api/browser_detection/models", (route) =>
    models ? route.fulfill({ json: models }) : route.fulfill({ status: 404 }),
  );
  await page.route("**/assets/detection.worker*.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: worker }),
  );
  await page.addInitScript(() => {
    // not every browser that runs the tests has it
    Object.defineProperty(navigator, "gpu", { value: {}, configurable: true });
  });
}

/**
 * Stay with the model from the start. The stand-ins are so quick that the page would
 * soon let a stronger one take over, which starts a new worker.
 */
export async function keepModel(page: Page) {
  await page.addInitScript((model) => {
    localStorage.setItem(
      "browser-detection-size",
      JSON.stringify({ model, index: 0, isLargest: true }),
    );
  }, MODELS.gpu.id);
}

export function chipOf(page: Page) {
  return page.getByTestId("device-detection-chip").first();
}

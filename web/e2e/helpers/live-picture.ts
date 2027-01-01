/** A live camera that shows what a test wants this device to find there. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Locator, Page } from "@playwright/test";
import { expect, type FrigateApp } from "../fixtures/frigate-test";
import type { Box } from "../../src/lib/browser-detection/boxes";
import {
  ANSWER,
  keepModel,
  type LookRequest,
  openPage,
  type Setup,
} from "./device-detection";

/** A single picture of a gray wall, 1280 by 720. */
const PICTURE = readFileSync(
  resolve(
    fileURLToPath(import.meta.url),
    "../../fixtures/mock-data/live-picture.mpegts",
  ),
);
const PICTURE_INTERVAL = 50;

/** Finds whatever self.objects is at the moment. Every picture looks gray to it. */
export const WORKER = `
  ${ANSWER}
  self.objects = [];
  self.onmessage = ({ data }) => {
    if (data.type === "load") {
      const device = { kind: "gpu", vendor: "apple", half: true };
      self.postMessage({ type: "loaded", device });
    } else {
      const objects = self.objects.map((object) => ({ score: 0.9, ...object }));
      const copy = data.wantsCopy ? new Uint8Array(32 * 18).fill(128) : undefined;
      answer(data, objects, { runTime: 8, copy });
    }
  };
`;

type LiveObject = {
  label?: string;
  score?: number;
  box: Box;
  /** Whether it takes a closer look to find it. */
  isTiny?: boolean;
};

export class LivePicture {
  constructor(private readonly page: Page) {}

  /** The one that looks for objects. There may be others, for example for faces. */
  private get worker() {
    return this.page
      .workers()
      .find((worker) => worker.url().includes("/detection.worker"))!;
  }

  /** Let this device find something else from now on. */
  async show(...objects: LiveObject[]) {
    await this.worker.evaluate(
      (objects) => {
        Object.assign(self, { objects });
      },
      objects.map((object) => ({ label: "person", ...object })),
    );
  }

  private async requests(): Promise<LookRequest[]> {
    return this.worker.evaluate(
      () => (self as unknown as { requests: LookRequest[] }).requests,
    );
  }

  /**
   * Wait until this device has looked at the picture a few times more.
   *
   * @returns What it has looked at meanwhile
   */
  async look(times = 2): Promise<LookRequest[]> {
    const { length } = await this.requests();
    const since = async () => (await this.requests()).slice(length);
    await expect
      .poll(async () => (await since()).length)
      .toBeGreaterThanOrEqual(times);
    return since();
  }

  /** The boxes around the objects, in the order in which they were found. */
  get boxes() {
    return this.page.getByTestId("live-object-boxes").getByRole("button");
  }

  /** How much the picture is magnified. */
  zoom() {
    return this.page
      .locator(".react-transform-component")
      .evaluate(
        (element) => new DOMMatrix(getComputedStyle(element).transform).a,
      );
  }

  /** Where in the picture an object starts, from 0 to 1. */
  leftOf(box: Locator) {
    return box.evaluate(
      (element) =>
        new DOMMatrix(getComputedStyle(element).transform).e /
        // it may be gone by now
        (element.parentElement?.clientWidth ?? NaN),
    );
  }

  /** How far an object is from the middle of the view, as a share of the view. */
  async offsetOf(box: Locator) {
    const view = await this.page.locator("#player-container").boundingBox();
    const place = await box.boundingBox();

    if (!view || !place) {
      return Infinity;
    }

    return Math.max(
      Math.abs(place.x + place.width / 2 - view.x - view.width / 2) /
        view.width,
      Math.abs(place.y + place.height / 2 - view.y - view.height / 2) /
        view.height,
    );
  }
}

/** Open the page of a camera, once its live picture is there. */
export async function openLivePicture(
  app: FrigateApp,
  setup: Setup = {},
): Promise<LivePicture> {
  const { page } = app;
  await openPage(app, "/#front_door", {
    worker: WORKER,
    ...setup,
    mock: async (page) => {
      await setup.mock?.(page);
      await keepModel(page);
      await page.routeWebSocket("**/live/jsmpeg/**", (socket) => {
        const timer = setInterval(() => socket.send(PICTURE), PICTURE_INTERVAL);
        socket.onClose(() => clearInterval(timer));
      });
    },
  });
  await expect.poll(() => page.workers().length).toBe(1);
  await expect(page.getByTestId("live-object-boxes")).toBeAttached({
    timeout: 10_000,
  });
  return new LivePicture(page);
}

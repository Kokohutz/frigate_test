/**
 * Plays the server when it gives work away to devices, such as pictures from recordings
 * to look at.
 */
import type { Page, Route } from "@playwright/test";

/** A picture that can't be decoded. */
export const DAMAGED = Buffer.from([0]);

/** The video that the decoder below knows. */
export const VIDEO = {
  codec: "avc1.4d401f",
  description: Buffer.from([1, 2, 3]).toString("base64"),
  width: 640,
  height: 360,
};

/** Not every browser that runs the tests can decode what cameras record. */
const DECODER = `
  window.EncodedVideoChunk = class {
    constructor(chunk) {
      Object.assign(this, chunk);
    }
  };
  window.VideoDecoder = class {
    static async isConfigSupported({ codec }) {
      return { supported: codec.startsWith("avc1") };
    }
    constructor({ output, error }) {
      this.output = output;
      this.error = error;
      this.decodeQueueSize = 0;
      this.state = "unconfigured";
    }
    configure({ codec, description }) {
      if (codec !== "avc1.4d401f" || String(description) !== "1,2,3") {
        throw new TypeError("Not what the server said");
      }
      this.state = "configured";
      this.needsKey = true;
    }
    decode({ type, data, timestamp }) {
      if ((this.needsKey && type !== "key") || data[0] === 0) {
        throw new DOMException("Damaged", "DataError");
      }
      this.needsKey = false;
      if (data[0] === 1) {
        // it only notices later
        this.state = "closed";
        this.error(new DOMException("Damaged", "EncodingError"));
        return;
      }
      const picture = new OffscreenCanvas(640, 360);
      picture.getContext("2d").fillRect(0, 0, 640, 360);
      this.output(new VideoFrame(picture, { timestamp }));
    }
    async flush() {}
    close() {
      this.state = "closed";
    }
  };
`;

/** All packages start with the length of their header, then comes what it's about. */
export function packWork(header: object, parts: Buffer[]): Buffer {
  const json = Buffer.from(JSON.stringify(header));
  const length = Buffer.alloc(4);
  length.writeUInt32LE(json.length);
  return Buffer.concat([length, json, ...parts]);
}

/** @template Result - What devices send for a package, besides who they are. */
export class WorkServer<Result = { pictures: unknown[] }> {
  /** What devices have asked for. */
  readonly requests: { page: string }[] = [];
  readonly results: ({ id: string; page: string } & Result)[] = [];
  /** Whether somebody else has got the work of those who tell their results. */
  isTooLate = false;
  private readonly answers: (Buffer | string | number)[] = [];
  private readonly waiting: Route[] = [];

  /**
   * @param nextPath - Where devices ask for work, below the address of the API.
   * @param resultPath - Where they send what has come out.
   */
  constructor(
    private readonly nextPath: string,
    private readonly resultPath: string,
  ) {}

  async install(page: Page) {
    const parts = this.resultPath.split("/");
    const place = parts.indexOf("*") - parts.length;
    await page.route(`**/api/${this.resultPath}`, async (route) => {
      const id = route.request().url().split("/").at(place)!;
      this.results.push({ id, ...route.request().postDataJSON() });
      await route.fulfill(
        this.isTooLate
          ? { status: 404, json: { success: false } }
          : { json: { success: true, found: 0 } },
      );
    });
    // this may also look like the address of some results, and the last one counts
    await page.route(`**/api/${this.nextPath}`, async (route) => {
      this.requests.push(route.request().postDataJSON());
      this.waiting.push(route);
      await this.answer();
    });
    await page.addInitScript({ content: DECODER });
  }

  /**
   * Answer whoever asks next: with a package, with why there's nothing to do, or with
   * an error. Until then, they wait.
   */
  async next(answer: Buffer | string | number) {
    this.answers.push(answer);
    await this.answer();
  }

  private async answer() {
    while (this.answers.length > 0 && this.waiting.length > 0) {
      const answer = this.answers.shift()!;
      const route = this.waiting.shift()!;

      if (Buffer.isBuffer(answer)) {
        await route.fulfill({
          body: answer,
          contentType: "application/octet-stream",
        });
      } else if (typeof answer === "string") {
        await route.fulfill({ status: 204, headers: { "x-reason": answer } });
      } else {
        await route.fulfill({ status: answer });
      }
    }
  }
}

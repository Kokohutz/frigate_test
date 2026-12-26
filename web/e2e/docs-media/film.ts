/** Makes videos out of drawn pictures, with the help of a browser and ffmpeg. */
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Browser, Page } from "@playwright/test";
import { HEIGHT, WIDTH } from "./draw";

const FFMPEG = process.env.FFMPEG ?? "ffmpeg";

const FORMATS = {
  // the only one that JSMpeg plays
  live: "-c:v mpeg1video -r 25 -g 1 -q:v 2 -f mpegts",
  // plays wherever pictures do, again and again
  show: "-c:v libwebp_anim -q:v 62 -compression_level 6 -loop 0 -y -f webp",
};

/** @param file Where to save it, instead of getting it back */
function encode(
  pictures: Buffer[],
  rate: number,
  format: keyof typeof FORMATS,
  file = "-",
): Buffer {
  const options = [
    ...["-loglevel", "error", "-f", "image2pipe", "-c:v", "png"],
    ...["-framerate", String(rate), "-i", "-", ...FORMATS[format].split(" ")],
  ];
  return execFileSync(FFMPEG, [...options, file], {
    input: Buffer.concat(pictures),
    maxBuffer: 2 ** 28,
  });
}

const FONT = readFileSync(
  fileURLToPath(
    new URL("../../src/assets/fonts/Inter-Medium.woff2", import.meta.url),
  ),
).toString("base64");

/** Pictures of a page, and what there is to see. */
export type Scene = { caption: string; pictures: Buffer[] };

const SHOW_STYLE = `
  @font-face { font-family: Inter; src: url(data:font/woff2;base64,${FONT}) }
  body { margin: 0; background: #101113; color: #f5f5f5; font: 24px Inter }
  img { display: block; width: 1200px; height: 675px }
  p { margin: 0; padding: 0 24px; line-height: 64px; text-align: center }
`;

export class Studio {
  private constructor(private readonly page: Page) {}

  static async open(browser: Browser): Promise<Studio> {
    const viewport = { width: WIDTH, height: HEIGHT };
    // JSMpeg mixes up the colors of pictures with an odd width
    return new Studio(
      await browser.newPage({ viewport, deviceScaleFactor: 1 }),
    );
  }

  close() {
    return this.page.close();
  }

  private async paint(drawing: string): Promise<Buffer> {
    const style = `body { margin: 0 } svg { width: ${WIDTH}px; height: auto }`;
    await this.page.setContent(`<style>${style}</style>${drawing}`);
    return this.page.screenshot();
  }

  /** One picture of live video, which can be sent whenever it's time for it. */
  async live(drawing: string): Promise<Buffer> {
    return encode([await this.paint(drawing)], 25, "live");
  }

  /** Put scenes one after the other, each with its caption, and save that as one picture. */
  async show(scenes: Scene[], rate: number, file: string) {
    const size = { width: 1200, height: 739 };
    await this.page.setViewportSize(size);
    const all: Buffer[] = [];

    for (const { caption, pictures } of scenes) {
      await this.page.setContent(
        `<style>${SHOW_STYLE}</style><img alt=""><p>${caption}</p>`,
      );
      await this.page.evaluate(() => document.fonts.load("24px Inter"));

      for (const picture of pictures) {
        await this.page.locator("img").evaluate(
          async (image: HTMLImageElement, url) => {
            image.src = url;
            await image.decode();
          },
          `data:image/png;base64,${picture.toString("base64")}`,
        );
        all.push(await this.page.screenshot());
      }
    }

    encode(all, rate, "show", file);
  }
}

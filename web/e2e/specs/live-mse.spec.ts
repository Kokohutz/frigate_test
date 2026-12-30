/**
 * The live video that a browser puts together itself, piece by piece (MSE).
 *
 * The server is a stand-in that plays a short clip. It says when a connection comes, and
 * sends only what a test wants.
 */
import type { WebSocketRoute } from "@playwright/test";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";

const CLIP = readFileSync(
  resolve(
    dirname(fileURLToPath(import.meta.url)),
    "../fixtures/mock-data/recording.mp4",
  ),
);
/** What the clip begins with, and then its pieces of one second each. */
const [HEADER, ...PIECES] = split(CLIP);

/** Cut a clip in front of each of its pieces. */
function split(clip: Buffer): Buffer[] {
  const cuts = [0];

  for (let at = 0; at < clip.length; at += clip.readUInt32BE(at)) {
    const type = clip.toString("latin1", at + 4, at + 8);

    if (type === "moof" || type === "mfra") {
      cuts.push(at);
    }
  }

  // the last one is only a table of contents
  return cuts.slice(0, -1).map((cut, i) => clip.subarray(cut, cuts[i + 1]));
}

/** The page has asked for the video. */
class Connection {
  isOpen = true;
  private next = 0;

  constructor(
    private readonly socket: WebSocketRoute,
    codecs: string,
  ) {
    const value = `video/mp4; codecs="${codecs}"`;
    socket.send(JSON.stringify({ type: "mse", value }));
    socket.send(HEADER);
    socket.onClose(() => (this.isOpen = false));
  }

  /** Send this many bytes that mean nothing, in many messages. */
  fill(size: number) {
    const box = Buffer.alloc(size);
    box.writeUInt32BE(size, 0);
    box.write("free", 4, "latin1");

    for (let at = 0; at < size; at += 65536) {
      this.socket.send(box.subarray(at, at + 65536));
    }
  }

  send(seconds: number) {
    for (let i = 0; i < seconds; i++) {
      this.socket.send(PIECES[this.next++]);
    }
  }
}

/** Open the live page, where the front door has a video of this kind. */
async function openLivePage(
  app: FrigateApp,
  {
    path = "/",
    codecs = "vp09.00.10.08",
    webrtc = { candidates: [], ice_servers: [] } as Record<string, unknown>,
  } = {},
) {
  const { page } = app;
  const connections: Connection[] = [];
  /** The other way to play is worse, and costs the server more. */
  const others: string[] = [];
  await page.clock.install();
  await app.installDefaults({
    config: {
      go2rtc: {
        streams: { front_door: ["rtsp://camera"] },
        webrtc,
      },
    },
  });
  await page.route("**/api/go2rtc/streams/front_door**", (route) =>
    route.fulfill({ json: { producers: [], consumers: [] } }),
  );
  await page.routeWebSocket("**/live/**", (socket) => {
    if (socket.url().endsWith("live/mse/api/ws?src=front_door")) {
      socket.onMessage((message) => {
        if (JSON.parse(message.toString()).type === "mse") {
          connections.push(new Connection(socket, codecs));
        }
      });
    } else {
      others.push(socket.url());
    }
  });
  // the page thinks again about how to play a camera when it knows more
  const metadata = page.waitForResponse("**/api/go2rtc/streams/front_door**");
  await app.goto(path);
  await metadata;
  return { connections, others, video: page.locator("video") };
}

test.describe("Live video in pieces @high @mobile", () => {
  test("goes on after a short pause of the movement", async ({
    frigateApp,
  }) => {
    const { page, ws } = frigateApp;
    const { connections, others, video } = await openLivePage(frigateApp);
    const hasPlayed = (seconds: number) =>
      expect
        .poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime))
        .toBeGreaterThan(seconds);

    ws.send("front_door/motion", "ON");
    await expect.poll(() => connections.length).toBe(1);
    connections[0].send(3);
    await hasPlayed(0.5);

    ws.send("front_door/motion", "OFF");
    await page.clock.fastForward(1000);
    await expect.poll(() => connections[0].isOpen).toBe(false);

    // the camera takes its time to send something again
    ws.send("front_door/motion", "ON");
    await expect.poll(() => connections.length).toBe(2);
    await page.clock.fastForward(7000);
    connections[1].send(3);
    await hasPlayed(0.5);
    expect(connections).toHaveLength(2);
    expect(connections[1].isOpen).toBe(true);
    expect(others).toEqual([]);
  });

  test("gives way to another player if it gets stuck", async ({
    frigateApp,
  }) => {
    const { page, ws } = frigateApp;
    const { connections, others } = await openLivePage(frigateApp);
    ws.send("front_door/motion", "ON");
    await expect.poll(() => connections.length).toBe(1);
    connections[0].send(2);
    await expect
      .poll(async () => {
        await page.clock.fastForward(1000);
        return others;
      })
      .toEqual([expect.stringMatching(/live\/jsmpeg\/front_door$/)]);
    expect(connections[0].isOpen).toBe(false);
  });

  test("shows something else if the browser can only play the sound", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    // what comes for a camera with H.265, which not every browser knows
    const { connections, others } = await openLivePage(frigateApp, {
      path: "/#front_door",
      codecs: "mp4a.40.2",
    });
    await expect
      .poll(() => others)
      .toEqual([expect.stringMatching(/live\/jsmpeg\/front_door$/)]);
    expect(connections).toHaveLength(1);
    expect(connections[0].isOpen).toBe(false);
    await expect(
      page.getByText("This browser can't play the full-size video").first(),
    ).toBeInViewport({ ratio: 1 });
  });

  test("takes in much more at once than a small stream has", async ({
    frigateApp,
  }) => {
    const { page, ws } = frigateApp;
    const { connections, video } = await openLivePage(frigateApp);
    ws.send("front_door/motion", "ON");
    await expect.poll(() => connections.length).toBe(1);
    // a box that every player skips, as large as the pictures of a 4K camera
    connections[0].fill(6 * 1024 * 1024);
    connections[0].send(3);
    await expect
      .poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime))
      .toBeGreaterThan(0.5);
    await expect(page.locator("canvas")).toHaveCount(0);
  });

  test("doesn't wait forever for another way that isn't there", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    // whether it could play the video with WebRTC only turns out later, as go2rtc
    // never answers here
    const { others } = await openLivePage(frigateApp, {
      path: "/#front_door",
      codecs: "mp4a.40.2",
      webrtc: { ice_servers: [] },
    });
    const isLowQuality = (url: string) => /live\/jsmpeg\/front_door$/.test(url);
    await expect(
      page.getByText("This browser can't play the full-size video").first(),
    ).toBeVisible();
    expect(others.filter(isLowQuality)).toEqual([]);
    await expect
      .poll(async () => {
        await page.clock.fastForward(2000);
        return others.filter(isLowQuality).length;
      })
      .toBe(1);
  });

  test("small tiles get the small stream", async ({ frigateApp }) => {
    const { page, ws } = frigateApp;
    const asked: string[] = [];
    await frigateApp.installDefaults({
      config: {
        go2rtc: {
          streams: {
            front_door: ["rtsp://camera/1"],
            front_door_sub: ["rtsp://camera/2"],
          },
          webrtc: { candidates: [], ice_servers: [] },
        },
        cameras: {
          front_door: {
            live: { streams: { Small: "front_door_sub" } },
            ffmpeg: {
              inputs: [
                { path: "rtsp://127.0.0.1:8554/front_door", roles: ["record"] },
                {
                  path: "rtsp://127.0.0.1:8554/front_door_sub",
                  roles: ["detect"],
                },
              ],
            },
          },
        },
      },
    });
    await page.route("**/api/go2rtc/streams/**", (route) =>
      route.fulfill({ json: { producers: [], consumers: [] } }),
    );
    await page.routeWebSocket("**/live/mse/**", (socket) => {
      asked.push(new URL(socket.url()).searchParams.get("src")!);
    });
    await frigateApp.goto("/");
    ws.send("front_door/motion", "ON");
    await expect
      .poll(() => new Set(asked))
      .toEqual(new Set(["front_door_sub"]));

    // there's room for all of it on the page of the camera
    asked.length = 0;
    await frigateApp.goto("/#front_door");
    await expect.poll(() => asked).toContain("front_door");
  });
});

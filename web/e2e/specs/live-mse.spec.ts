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

  constructor(private readonly socket: WebSocketRoute) {
    const value = 'video/mp4; codecs="vp09.00.10.08"';
    socket.send(JSON.stringify({ type: "mse", value }));
    socket.send(HEADER);
    socket.onClose(() => (this.isOpen = false));
  }

  send(seconds: number) {
    for (let i = 0; i < seconds; i++) {
      this.socket.send(PIECES[this.next++]);
    }
  }
}

/** Open the live page, where the front door has a video of this kind. */
async function openLivePage(app: FrigateApp) {
  const { page } = app;
  const connections: Connection[] = [];
  /** The other way to play is worse, and costs the server more. */
  const others: string[] = [];
  await page.clock.install();
  await app.installDefaults({
    config: {
      go2rtc: {
        streams: { front_door: ["rtsp://camera"] },
        webrtc: { candidates: [], ice_servers: [] },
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
          connections.push(new Connection(socket));
        }
      });
    } else {
      others.push(socket.url());
    }
  });
  // the page thinks again about how to play a camera when it knows more
  const metadata = page.waitForResponse("**/api/go2rtc/streams/front_door**");
  await app.goto("/");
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
});

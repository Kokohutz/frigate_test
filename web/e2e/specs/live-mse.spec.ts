/** The live video that a browser puts together itself, piece by piece (MSE). */
import { type Locator } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { installLiveVideo, videoSettings } from "../helpers/live-video";

/** Open the live page, where the front door has a video of this kind. */
async function openLivePage(
  app: FrigateApp,
  {
    path = "/",
    codecs = undefined as string | undefined,
    webrtc = undefined as Record<string, unknown> | undefined,
  } = {},
) {
  const { page } = app;
  await page.clock.install();
  await app.installDefaults({ config: videoSettings(webrtc) });
  const { connections, others, server } = await installLiveVideo(page, codecs);
  // the page thinks again about how to play a camera when it knows more
  const metadata = page.waitForResponse("**/api/go2rtc/streams/front_door**");
  await app.goto(path);
  await metadata;
  return { connections, others, server, video: page.locator("video") };
}

/** Wait until the video has played for so long. */
const hasPlayed = (video: Locator, seconds: number) =>
  expect
    .poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime))
    .toBeGreaterThan(seconds);

const isLowQuality = (url: string) => /live\/jsmpeg\/front_door$/.test(url);

test.describe("Live video in pieces @high @mobile", () => {
  test("goes on after a short pause of the movement", async ({
    frigateApp,
  }) => {
    const { page, ws } = frigateApp;
    const { connections, others, video } = await openLivePage(frigateApp);

    ws.send("front_door/motion", "ON");
    await expect.poll(() => connections.length).toBe(1);
    connections[0].send(3);
    await hasPlayed(video, 0.5);

    ws.send("front_door/motion", "OFF");
    await page.clock.fastForward(1000);
    await expect.poll(() => connections[0].isOpen).toBe(false);

    // the camera takes its time to send something again
    ws.send("front_door/motion", "ON");
    await expect.poll(() => connections.length).toBe(2);
    await page.clock.fastForward(7000);
    connections[1].send(3);
    await hasPlayed(video, 0.5);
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

test.describe("Live video after its connection has broken @high @mobile", () => {
  test("comes back by itself, with the last picture meanwhile", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { connections, others, video } = await openLivePage(frigateApp, {
      path: "/#front_door",
    });
    await expect.poll(() => connections.length).toBe(1);
    connections[0].send(3);
    await hasPlayed(video, 0.5);

    await connections[0].hangUp();
    await expect.poll(() => connections.length).toBe(2);
    await expect(page.locator("canvas:visible")).toHaveCount(1);
    await expect(video).toBeHidden();

    connections[1].send(3);
    await expect(video).toBeVisible();
    await hasPlayed(video, 0.5);
    await expect(page.locator("canvas:visible")).toHaveCount(0);
    expect(others).toEqual([]);
  });

  test("waits for a server that starts again", async ({ frigateApp }) => {
    const { page, ws } = frigateApp;
    const { connections, others, server, video } =
      await openLivePage(frigateApp);
    ws.send("front_door/motion", "ON");
    await expect.poll(() => connections.length).toBe(1);
    connections[0].send(3);
    await hasPlayed(video, 0.5);

    server.isDown = true;
    await connections[0].hangUp();
    // it doesn't ask all the time, as many pages may be open
    await expect.poll(() => server.refused).toBe(1);
    await page.clock.fastForward(1000);
    await expect.poll(() => server.refused).toBe(2);

    server.isDown = false;
    await page.clock.fastForward(1000);
    await expect.poll(() => connections.length).toBe(2);
    connections[1].send(3);
    await expect(video).toBeVisible();
    await hasPlayed(video, 0.5);
    expect(others).toEqual([]);
  });

  for (const path of ["/", "/#front_door"]) {
    test(`shows something else if it stays away, and tries again later (${path})`, async ({
      frigateApp,
    }) => {
      const { page, ws } = frigateApp;
      const { connections, others, server, video } = await openLivePage(
        frigateApp,
        { path },
      );
      ws.send("front_door/motion", "ON");
      await expect.poll(() => connections.length).toBe(1);
      connections[0].send(3);
      await hasPlayed(video, 0.5);

      server.isDown = true;
      await connections[0].hangUp();
      await expect.poll(() => server.refused).toBe(1);
      expect(others).toEqual([]);
      await expect
        .poll(async () => {
          await page.clock.fastForward(1000);
          return others.filter(isLowQuality).length;
        })
        .toBe(1);
      const refused = server.refused;

      server.isDown = false;
      await page.clock.fastForward(50_000);
      expect(connections).toHaveLength(1);
      expect(server.refused).toBe(refused);
      await page.clock.fastForward(11_000);
      await expect.poll(() => connections.length).toBe(2);
      connections[1].send(3);
      await expect(video).toBeVisible();
      await hasPlayed(video, 0.5);
    });
  }

  test("shows something else if it breaks again and again", async ({
    frigateApp,
  }) => {
    const { connections, others, video } = await openLivePage(frigateApp, {
      path: "/#front_door",
    });
    await expect.poll(() => connections.length).toBe(1);
    connections[0].send(3);
    await hasPlayed(video, 0.5);
    await connections[0].hangUp();
    await expect.poll(() => connections.length).toBe(2);
    connections[1].send(3);
    await hasPlayed(video, 0.5);

    await connections[1].hangUp();
    await expect.poll(() => others.filter(isLowQuality).length).toBe(1);
    expect(connections).toHaveLength(2);
  });

  test("connects again if it gets stuck after it has played well", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { connections, others, video } = await openLivePage(frigateApp, {
      path: "/#front_door",
    });
    await expect.poll(() => connections.length).toBe(1);
    connections[0].send(3);
    await hasPlayed(video, 0.5);

    for (let i = 0; i < 7; i++) {
      await page.clock.fastForward(1500);
      const progress = video.evaluate(
        (v) =>
          new Promise<void>((resolve) =>
            v.addEventListener("progress", () => resolve(), { once: true }),
          ),
      );
      connections[0].send(1);
      await progress;
    }

    // it's still connected, but nothing comes any more
    await expect
      .poll(async () => {
        await page.clock.fastForward(1000);
        return connections.length;
      })
      .toBe(2);
    expect(connections[0].isOpen).toBe(false);
    connections[1].send(3);
    await expect(video).toBeVisible();
    await hasPlayed(video, 0.5);
    expect(others).toEqual([]);
  });

  test("isn't tried again if the browser can't play it", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { connections, others } = await openLivePage(frigateApp, {
      path: "/#front_door",
      codecs: "mp4a.40.2",
    });
    await expect.poll(() => others.filter(isLowQuality).length).toBe(1);
    await page.clock.fastForward(300_000);
    await page.clock.runFor(1000);
    expect(connections).toHaveLength(1);
  });

  test("never gives up where there's no other way to play it", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "An iPhone plays Birdseye with WebRTC");
    const { page } = frigateApp;
    await page.clock.install();
    await frigateApp.installDefaults({
      config: { birdseye: { enabled: true, restream: true } },
    });
    const { connections, server } = await installLiveVideo(
      page,
      undefined,
      "birdseye",
    );
    server.isDown = true;
    await frigateApp.goto("/#birdseye");
    await expect
      .poll(
        async () => {
          await page.clock.fastForward(1000);
          return server.refused;
        },
        { intervals: [100] },
      )
      .toBeGreaterThan(20);

    server.isDown = false;
    await page.clock.fastForward(1000);
    await expect.poll(() => connections.length).toBe(1);
    connections[0].send(3);
    await hasPlayed(page.locator("video"), 0.5);
  });
});

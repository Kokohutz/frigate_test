/** The live video that a browser puts together itself, piece by piece (MSE). */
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
  const { connections, others } = await installLiveVideo(page, codecs);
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

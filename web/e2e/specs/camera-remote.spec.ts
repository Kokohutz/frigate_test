/**
 * The remote of a camera: turning and zooming for as long as a button is held, talking
 * through its speaker, and turning all that on when the camera says that it can.
 */
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { openCamera } from "../helpers/remote";

/** Hold the mouse on something, and let go somewhere else. */
async function hold(app: FrigateApp, name: string) {
  const box = await app.page.getByRole("button", { name }).boundingBox();
  await app.page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
  await app.page.mouse.down();
  return async (x = 5, y = 5) => {
    await app.page.mouse.move(x, y);
    await app.page.mouse.up();
  };
}

test.describe("Moving a camera @high @mobile", () => {
  test("goes on until the button is let go, wherever that is", async ({
    frigateApp,
  }) => {
    const { moves, remote } = await openCamera(frigateApp, { moves: true });
    await expect(remote).toBeVisible();
    const letGo = await hold(frigateApp, "Move PTZ camera to the left");
    await expect.poll(moves).toEqual(["MOVE_LEFT"]);
    await letGo();
    await expect.poll(moves).toEqual(["MOVE_LEFT", "STOP"]);
    const stop = await hold(frigateApp, "Zoom PTZ camera in");
    await stop();
    await expect
      .poll(async () => (await moves()).slice(2))
      .toEqual(["ZOOM_IN", "STOP"]);
  });

  test("ends if the window is left", async ({ frigateApp }) => {
    const { moves } = await openCamera(frigateApp, { moves: true });
    const letGo = await hold(frigateApp, "Move PTZ camera up");
    await expect.poll(moves).toEqual(["MOVE_UP"]);
    await frigateApp.page.evaluate(() =>
      window.dispatchEvent(new Event("blur")),
    );
    await expect.poll(moves).toEqual(["MOVE_UP", "STOP"]);
    // and only once
    await letGo();
    const stop = await hold(frigateApp, "Zoom PTZ camera out");
    await stop();
    await expect.poll(moves).toEqual(["MOVE_UP", "STOP", "ZOOM_OUT", "STOP"]);
  });

  test("works with keys, also with the remote hidden", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "Phones have no keys");
    const { page } = frigateApp;
    const { moves, remote } = await openCamera(frigateApp, { moves: true });
    await expect(remote).toBeVisible();
    await page.getByRole("button", { name: "Hide the remote" }).click();
    await expect(remote).toBeHidden();
    await page.keyboard.down("ArrowRight");
    await page.keyboard.up("ArrowRight");
    await page.keyboard.press("2");
    await expect.poll(moves).toEqual(["MOVE_RIGHT", "STOP", "preset_Garden"]);
    await page.getByRole("button", { name: "Show the remote" }).click();
    await expect(remote).toBeVisible();
  });

  test("a button can be held with the keyboard", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "Phones have no keys");
    const { page } = frigateApp;
    const { moves } = await openCamera(frigateApp, { moves: true });
    await page.getByRole("button", { name: "Move PTZ camera down" }).focus();
    await page.keyboard.down("Enter");
    await expect.poll(moves).toEqual(["MOVE_DOWN"]);
    await page.keyboard.up("Enter");
    await expect.poll(moves).toEqual(["MOVE_DOWN", "STOP"]);
  });

  test("shows only what the camera has", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { remote } = await openCamera(frigateApp, {
      moves: true,
      features: ["zoom", "focus"],
    });
    await expect(remote).toBeVisible();
    await expect(page.getByRole("group", { name: "Zoom" })).toBeVisible();
    await expect(page.getByRole("group", { name: "Focus" })).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Move PTZ camera up" }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Talk through the camera" }),
    ).toHaveCount(0);
  });
});

test.describe("Talking through a camera @high @mobile", () => {
  test("lasts as long as the button is held", async ({ frigateApp }) => {
    await frigateApp.page.clock.install();
    const { speaker, talk } = await openCamera(frigateApp, { talks: true });
    await expect(talk).toHaveText("Hold to talk");
    await expect(talk).toBeEnabled();
    expect(await speaker()).toBe("nothing");
    const letGo = await hold(frigateApp, "Talk through the camera");
    // longer than a tap
    await frigateApp.page.clock.fastForward(400);
    await expect(talk).toHaveText("Speak now");
    await expect.poll(speaker).toBe("voice");
    await letGo();
    await expect(talk).toHaveText("Hold to talk");
    // still there for the next sentence, but hears nothing
    expect(await speaker()).toBe("silence");
  });

  test("goes on after a tap, until the next one", async ({ frigateApp }) => {
    const { speaker, talk } = await openCamera(frigateApp, { talks: true });
    await expect(talk).toBeEnabled();
    await talk.click();
    await expect(talk).toHaveText("On, tap to stop");
    await expect(talk).toHaveAttribute("aria-pressed", "true");
    await expect.poll(speaker).toBe("voice");
    await talk.click();
    await expect(talk).toHaveText("Hold to talk");
    expect(await speaker()).toBe("silence");
  });

  test("works with a key", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "Phones have no keys");
    const { page } = frigateApp;
    await page.clock.install();
    const { speaker, talk } = await openCamera(frigateApp, { talks: true });
    await expect(talk).toBeEnabled();
    await page.keyboard.down("t");
    await page.clock.fastForward(400);
    await expect(talk).toHaveText("Speak now");
    await expect.poll(speaker).toBe("voice");
    await page.keyboard.up("t");
    await expect(talk).toHaveText("Hold to talk");
    expect(await speaker()).toBe("silence");
  });

  test("gives the microphone back after a while, and when leaving", async ({
    frigateApp,
  }) => {
    await frigateApp.page.clock.install();
    const { speaker, talk } = await openCamera(frigateApp, { talks: true });
    await expect(talk).toBeEnabled();
    await talk.click();
    await expect.poll(speaker).toBe("voice");
    await talk.click();
    await frigateApp.page.clock.fastForward(21_000);
    await expect.poll(speaker).toBe("nothing");
    await talk.click();
    await expect.poll(speaker).toBe("voice");
    await frigateApp.page.evaluate(() => (window.location.hash = ""));
    await expect.poll(speaker).toBe("nothing");
  });
});

test.describe("Talking without a microphone @high @mobile", () => {
  test.use({ expectedErrors: [/Can't talk to the camera/] });

  test("tells if there is no microphone", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { talk } = await openCamera(frigateApp, { talks: true });
    await expect(talk).toBeEnabled();
    await page.evaluate(() => {
      navigator.mediaDevices.getUserMedia = () =>
        Promise.reject(new DOMException("no", "NotAllowedError"));
    });
    await talk.click();
    await expect(page.getByText(/microphone/i).first()).toBeVisible();
    await expect(talk).toHaveText("Hold to talk");
  });
});

test.describe("Turning the remote on @high @mobile", () => {
  test("is offered when the camera says that it can", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { offer, remote, server, talk } = await openCamera(frigateApp);
    server.notReady = 1;
    await expect(offer).toContainText(
      "This camera can move, and you can talk through it.",
    );
    await offer.getByRole("button", { name: "Set up" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("What Tapo C225 says it can do.");
    await expect(dialog).toContainText("2 saved places");
    await dialog.getByRole("button", { name: "Turn on" }).click();
    await expect(dialog).toBeHidden();
    expect(server.setUps).toEqual([
      { login: null, move: true, talk: true, app_password: null },
    ]);
    await expect(offer).toBeHidden();
    await expect(remote).toBeVisible();
    await expect(talk).toBeVisible();
    // the camera takes a moment
    await expect(
      page.getByRole("button", { name: "Move PTZ camera up" }),
    ).toBeVisible({ timeout: 10_000 });
  });

  test("can be declined for good", async ({ frigateApp }) => {
    const { offer, server } = await openCamera(frigateApp);
    await offer.getByRole("button", { name: "Not now" }).click();
    await expect(offer).toBeHidden();
    const asked = server.questions.length;
    server.views = 0;
    await frigateApp.page.reload();
    await expect.poll(() => server.views).toBeGreaterThan(0);
    await expect(offer).toBeHidden();
    expect(server.questions).toHaveLength(asked);
  });

  test("asks for another login if the camera wants one", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "The button for it is in the toolbar");
    const { page } = frigateApp;
    const { server } = await openCamera(frigateApp, {
      camera: { state: "login", abilities: null, talk: null },
    });
    await page
      .getByRole("button", { name: "Can this camera turn or talk?" })
      .click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("User name").fill("onvif");
    await dialog.getByLabel("Password").fill("secret");
    server.answer = {
      ...server.answer,
      state: "found",
      abilities: {
        make: "Tapo",
        model: "C225",
        turns: true,
        zooms: false,
        focuses: false,
        presets: 0,
        speaker: false,
        microphone: false,
      },
    };
    await dialog.getByRole("button", { name: "Log in" }).click();
    await dialog.getByRole("button", { name: "Turn on" }).click();
    await expect(dialog).toBeHidden();
    const login = { user: "onvif", password: "secret" };
    expect(server.questions.at(-1)).toEqual({ login: null, is_new: false });
    expect(server.questions.at(-2)).toEqual({ login, is_new: true });
    expect(server.setUps).toEqual([
      { login, move: true, talk: false, app_password: null },
    ]);
  });

  test("needs the password of the app for some makes", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { offer, server } = await openCamera(frigateApp, {
      moves: true,
      camera: { talk: "tapo" },
    });
    await expect(offer).toContainText("You can talk through this camera.");
    await offer.getByRole("button", { name: "Set up" }).click();
    const dialog = page.getByRole("dialog");
    const turnOn = dialog.getByRole("button", { name: "Turn on" });
    await expect(turnOn).toBeDisabled();
    await dialog.getByLabel("Password of your TP-Link account").fill("app");
    await turnOn.click();
    await expect(dialog).toBeHidden();
    expect(server.setUps).toEqual([
      { login: null, move: false, talk: true, app_password: "app" },
    ]);
  });

  test("says at once if the password of the app is wrong", async ({
    frigateApp,
  }) => {
    const { offer, server, talk } = await openCamera(frigateApp, {
      camera: { talk: "tapo" },
      moves: true,
    });
    server.appPassword = "right";
    await offer.getByRole("button", { name: "Set up" }).click();
    const dialog = frigateApp.page.getByRole("dialog");
    const password = dialog.getByLabel("Password of your TP-Link account");
    await password.fill("wrong");
    await dialog.getByRole("button", { name: "Turn on" }).click();
    await expect(dialog.getByRole("alert")).toContainText(
      "The camera doesn't take this password.",
    );
    await expect(password).toHaveAttribute("aria-invalid", "true");
    await password.fill("right");
    await expect(dialog.getByRole("alert")).toBeHidden();
    await dialog.getByRole("button", { name: "Turn on" }).click();
    await expect(dialog).toBeHidden();
    await expect(talk).toBeVisible();
  });

  test("tells what to do if only the app may talk", async ({ frigateApp }) => {
    const { offer, server } = await openCamera(frigateApp, {
      camera: { talk: null, talk_trouble: "closed" },
      moves: true,
    });
    await expect(offer).toContainText("only lets its own app use it");
    await offer.getByRole("button", { name: "Show how" }).click();
    const dialog = frigateApp.page.getByRole("dialog");
    await expect(dialog.getByRole("listitem").nth(-2)).toHaveText(
      "Turn on Third-Party Compatibility.",
    );
    await expect(dialog.getByRole("button", { name: "Turn on" })).toHaveCount(
      0,
    );
    server.answer = { ...server.answer, talk: "tapo", talk_trouble: null };
    await dialog.getByRole("button", { name: "Ask again" }).click();
    await expect(
      dialog.getByLabel("Password of your TP-Link account"),
    ).toBeVisible();
  });

  test("is nothing for people who may only watch", async ({ frigateApp }) => {
    const { offer, server } = await openCamera(frigateApp, {
      profile: viewerProfile(),
    });
    await expect.poll(() => server.views).toBeGreaterThan(0);
    await expect(offer).toBeHidden();
    expect(server.questions).toEqual([]);
  });
});

test.describe("The sound of a camera @high @mobile", () => {
  for (const { name, lines, says } of [
    {
      name: "a normal one",
      lines: [{ level: -50 }, { level: -22.5 }, { state: "done" }],
      says: "This camera has sound.",
    },
    {
      name: "one that's almost silent",
      lines: [{ level: -78 }, { level: -71 }, { state: "done" }],
      says: "it's almost silent",
    },
    {
      name: "one without a microphone",
      lines: [{ state: "none" }],
      says: "This camera sends no sound.",
    },
    {
      name: "one that's gone",
      lines: [{ state: "unreachable" }],
      says: "No video or sound came from the camera.",
    },
  ]) {
    test(`is measured: ${name}`, async ({ frigateApp }) => {
      const { offer, server } = await openCamera(frigateApp);
      server.sound = lines;
      await offer.getByRole("button", { name: "Set up" }).click();
      const dialog = frigateApp.page.getByRole("dialog");
      await dialog.getByRole("button", { name: "Check the sound" }).click();
      await expect(dialog.getByTestId("sound-verdict")).toContainText(says);
      const loudest = Math.max(
        ...lines.map((line) => ("level" in line ? line.level : -Infinity)),
      );

      if (Number.isFinite(loudest)) {
        await expect(dialog.getByRole("meter")).toHaveAttribute(
          "aria-valuetext",
          `${Math.round(loudest)} decibels`,
        );
      } else {
        await expect(dialog.getByRole("meter")).toHaveCount(0);
      }

      await expect(
        dialog.getByRole("button", { name: "Check again" }),
      ).toBeEnabled();
    });
  }
});

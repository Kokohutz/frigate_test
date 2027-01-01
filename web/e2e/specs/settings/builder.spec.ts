/**
 * What cameras do: blocks are put onto pictures, tried out, and saved as soon as they
 * work.
 */
import { expect, test } from "../../fixtures/frigate-test";
import { viewerProfile } from "../../fixtures/mock-data/profile";
import { FakeBuilder, openBuilder } from "../../helpers/builder";

test.describe("Settings builder @medium @mobile", () => {
  test("is what the settings open with", async ({ frigateApp }) => {
    await frigateApp.goto("/settings");

    if (!frigateApp.isMobile) {
      await expect(
        frigateApp.page.getByRole("heading", { name: "What cameras do" }),
      ).toBeVisible();
    }
  });

  test("tells in a sentence what a camera does", async ({ frigateApp }) => {
    const { page } = await openBuilder(frigateApp);

    await expect(
      page.getByText(/^Looks for people, and listens for sounds\./),
    ).toBeVisible();
    await expect(page.getByText(/kept for 7 days/)).toBeVisible();
  });

  test("looks at live pictures before it saves a block", async ({
    frigateApp,
  }) => {
    const builder = await openBuilder(frigateApp);

    await builder.drop("Cars", builder.picture());

    await expect(builder.card("cars")).toContainText(/live pictures/);
    await builder.expectState("cars", "Working");
    await expect(builder.card("cars")).toContainText(
      "in 10 of 10 live pictures of Front Door",
    );
    expect(builder.server.puts).toEqual([
      {
        config_data: {
          cameras: { front_door: { objects: { track: ["person", "car"] } } },
        },
        update_topics: ["config/cameras/front_door/objects"],
      },
    ]);
    await expect(
      builder.page.getByText(/^Looks for people and cars, and listens/),
    ).toBeVisible();
  });

  test("takes back what was saved", async ({ frigateApp }) => {
    const builder = await openBuilder(frigateApp);
    await expect(builder.undo).toBeDisabled();
    await builder.block("Cars").click();
    await builder.expectState("cars", "Working");

    await builder.undo.click();

    await expect(builder.card("cars")).toHaveCount(0);
    await expect(builder.undo).toBeDisabled();
    expect(builder.server.file.cameras.front_door).toEqual({});
  });

  test("sets a block for all cameras", async ({ frigateApp }) => {
    const builder = await openBuilder(frigateApp);

    await builder.drop(
      "Cars",
      builder.page.getByRole("button", { name: "All cameras" }),
    );

    await builder.expectState("cars", "Working");
    expect(builder.server.puts[0]).toEqual({
      config_data: { objects: { track: ["person", "car"] } },
      update_topics: ["config/cameras/*/objects"],
    });
    await expect(builder.picture("Garage")).toBeVisible();
  });

  test("has the picture to itself while the next block is dragged", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "The test isn't on the picture there");
    const builder = await openBuilder(frigateApp);
    const { page } = frigateApp;

    await builder.block("Cars").click();
    await builder.expectState("cars", "Working");
    const panel = page
      .locator("[data-drop-picture] [aria-hidden]")
      .filter({ hasText: "Working" });
    await expect(panel).toBeVisible();

    const block = (await builder.block("Zone").boundingBox())!;
    await page.mouse.move(block.x + 30, block.y + 15);
    await page.mouse.down();
    await page.mouse.move(block.x + 300, block.y - 60, { steps: 5 });
    await expect(panel).toHaveCount(0);
    await page.keyboard.press("Escape");
    await page.mouse.up();
  });

  test("lets a camera look for something if that's switched off", async ({
    frigateApp,
  }) => {
    const server = new FakeBuilder();
    server.detects = false;
    const builder = await openBuilder(frigateApp, server);

    await builder.block("Cars").click();

    await builder.expectState("cars", "Working");
    expect(server.file.cameras.front_door).toMatchObject({
      detect: { enabled: true },
    });
  });

  test("nothing happens to a block that's let go somewhere else", async ({
    frigateApp,
  }) => {
    const builder = await openBuilder(frigateApp);
    const menu = builder.page.getByText("Happening now");

    await builder.drop("Cars", menu);

    await expect(builder.card("cars")).toHaveCount(0);
    expect(builder.server.puts).toEqual([]);
  });

  test("Escape stops dragging", async ({ frigateApp }) => {
    const builder = await openBuilder(frigateApp);
    await builder.drag("Cars", builder.picture());
    await expect(builder.page.getByText("Drop it on Front Door")).toBeVisible();

    await builder.page.keyboard.press("Escape");
    await builder.page.mouse.up();

    await expect(builder.page.getByText("Drop it on Front Door")).toBeHidden();
    await expect(builder.card("cars")).toHaveCount(0);
  });
});

test.describe("Settings builder: areas @medium @mobile", () => {
  test("saves a zone where people walk", async ({ frigateApp }) => {
    const builder = await openBuilder(frigateApp);

    await builder.drag("Zone", builder.picture(), [0.3, 0.8]);
    await expect(
      builder.page.getByText("2 of 2 people came through here"),
    ).toBeVisible();
    await builder.page.mouse.up();

    await builder.expectState("zone:", "Working");
    const { zones, review } = builder.server.file.cameras.front_door as {
      zones: Record<string, { friendly_name: string; coordinates: string }>;
      review: unknown;
    };
    expect(zones.zone_1.friendly_name).toBe("Zone");
    expect(zones.zone_1.coordinates.split(",")).toHaveLength(8);
    expect(review).toEqual({ alerts: { required_zones: ["zone_1"] } });
  });

  test("doesn't save a zone where nobody walks, and finds a better place", async ({
    frigateApp,
  }) => {
    const builder = await openBuilder(frigateApp);

    await builder.drop("Zone", builder.picture(), [0.8, 0.3]);

    await builder.expectState("zone:", "Not saved");
    expect(builder.server.puts).toEqual([]);

    await builder
      .card("zone:")
      .getByRole("button", { name: "Put it where they walk" })
      .click();
    await builder.expectState("zone:", "Working");
    expect(builder.server.puts).toHaveLength(1);
  });

  test("saves it all the same if somebody wants that", async ({
    frigateApp,
  }) => {
    const builder = await openBuilder(frigateApp);
    await builder.drop("Zone", builder.picture(), [0.8, 0.3]);
    await builder.expectState("zone:", "Not saved");

    await builder
      .card("zone:")
      .getByRole("button", { name: "Save anyway" })
      .click();

    await expect.poll(() => builder.server.puts.length).toBe(1);
    await expect(builder.undo).toBeEnabled();
  });

  test("an area can be moved with the keyboard", async ({ frigateApp }) => {
    const builder = await openBuilder(frigateApp);
    await builder.drop("Zone", builder.picture(), [0.3, 0.8]);
    await builder.expectState("zone:", "Working");
    const before = JSON.stringify(builder.server.file.cameras.front_door);

    const corner = builder.page.getByRole("slider", {
      name: "Move corner 1 of the area",
    });
    await corner.focus();
    await corner.press("ArrowLeft");

    await expect.poll(() => builder.server.puts.length).toBe(2);
    expect(JSON.stringify(builder.server.file.cameras.front_door)).not.toBe(
      before,
    );
  });

  test("warns if an ignored area would hide people", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    // whoever never leaves the area isn't found anymore
    server.walks = [
      [
        [0.28, 0.78],
        [0.32, 0.82],
      ],
      [
        [0.32, 0.78],
        [0.28, 0.82],
      ],
    ];
    server.movement = { [12 * 16 + 4]: 10, [12 * 16 + 5]: 10 };
    const builder = await openBuilder(frigateApp, server);

    await builder.drop("Ignore an area", builder.picture(), [0.3, 0.8]);

    await builder.expectState("ignore:", "Not saved");
    await expect(builder.card("ignore:")).toContainText(
      "This would hide 2 of 2 people, too",
    );
    expect(server.puts).toEqual([]);
  });
});

test.describe("Settings builder: what happens then @medium @mobile", () => {
  test("records for a moment, and says how many days fit", async ({
    frigateApp,
  }) => {
    const server = new FakeBuilder();
    server.file.cameras.front_door = { record: { enabled: false } };
    server.free = 30_000;
    const builder = await openBuilder(frigateApp, server);

    await builder.block("Record").click();

    // a day of this camera takes 8640 MiB, and it starts with 7 days
    await builder.expectState("record", "Not saved");
    expect(server.trials).toEqual(["front_door"]);
    expect(server.puts).toEqual([]);

    await builder
      .card("record")
      .getByRole("button", { name: "Use 3 days" })
      .click();
    await builder.expectState("record", "Working");
    // it's known already how much it takes
    expect(server.trials).toEqual(["front_door"]);
    expect(server.ended).toContain("front_door");
    expect(server.file.cameras.front_door).toMatchObject({
      record: { enabled: true, continuous: { days: 3 } },
    });
  });

  test("says so if not even a day fits", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    server.file.cameras.front_door = { record: { enabled: false } };
    server.free = 5_000;
    const builder = await openBuilder(frigateApp, server);

    await builder.block("Record").click();

    await builder.expectState("record", "Not saved");
    await expect(builder.card("record")).toContainText("One day needs about");
    await expect(
      builder.card("record").getByRole("button", { name: "Keep only clips" }),
    ).toBeVisible();
  });

  test("asks whether the test message has arrived", async ({ frigateApp }) => {
    const builder = await openBuilder(frigateApp);

    await builder.block("Tell me").click();

    await builder.expectState("message:", "Your turn");
    expect(builder.server.tests).toEqual([
      { channel: "telegram", settings: {}, camera: "front_door" },
    ]);
    expect(builder.server.puts).toEqual([]);

    await builder
      .card("message:")
      .getByRole("button", { name: "Yes, it's here" })
      .click();
    await expect.poll(() => builder.server.puts.length).toBe(1);
    expect(builder.server.puts[0].config_data).toMatchObject({
      messages: {
        rules: [
          {
            objects: ["person"],
            cameras: ["front_door"],
            channels: ["telegram"],
          },
        ],
      },
    });
  });

  test("leaves out the way that doesn't work", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    server.ready = ["push", "telegram"];
    server.answer = (channel) =>
      channel === "push"
        ? { success: false, trouble: "unreachable", detail: "" }
        : { success: true };
    const builder = await openBuilder(frigateApp, server);
    await builder.block("Tell me").click();
    await builder.expectState("message:", "Not saved");

    await builder
      .card("message:")
      .getByRole("button", { name: "Leave out Push notifications" })
      .click();

    await builder.expectState("message:", "Your turn");
  });

  test("listens for other sounds on one camera", async ({ frigateApp }) => {
    const builder = await openBuilder(frigateApp);
    const { page, server } = builder;
    const card = builder.card("sounds");
    await expect(card).toContainText("7 kinds");
    await card.getByRole("button").first().click();
    await expect(card).toContainText("Set for all cameras");

    await card.getByRole("button", { name: "Doorbell" }).click();

    await builder.expectState("sounds", "Working");
    await expect(card).toContainText(
      "The camera sends sound. Devices that have Frigate open listen to it.",
    );
    expect(server.puts).toEqual([
      {
        config_data: {
          cameras: {
            front_door: {
              sounds: {
                enabled: true,
                listen: [
                  ...["fire_alarm", "co_alarm", "shatter", "siren"],
                  ...["car_alarm", "crying", "bark", "doorbell"],
                ],
              },
            },
          },
        },
        update_topics: ["config/cameras/front_door/sounds"],
      },
    ]);
    await expect(card).toContainText("Own setting of this camera");

    await card.getByRole("button", { name: "Same as all cameras" }).click();
    await expect(card).toContainText("Set for all cameras");
    expect(server.puts[1].config_data).toEqual({
      cameras: { front_door: { sounds: { enabled: null, listen: null } } },
    });

    await card.getByRole("button", { name: "Turn off here" }).click();
    await expect(card).toHaveCount(0);
    expect(server.puts[2].config_data).toEqual({
      cameras: { front_door: { sounds: { enabled: false } } },
    });
    await expect(page.getByText(/^Looks for people\./)).toBeVisible();
  });

  test("listens for the same everywhere again", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    server.file.cameras = {
      front_door: { sounds: { enabled: false } },
      backyard: { sounds: { listen: ["bark"] } },
      garage: {},
    };
    const builder = await openBuilder(frigateApp, server);
    const card = builder.card("sounds");
    await builder.page.getByRole("button", { name: "All cameras" }).click();
    await card.getByRole("button").first().click();
    await expect(card).toContainText("Only on Backyard and Garage");

    await card.getByRole("button", { name: "Use on all cameras" }).click();

    await builder.expectState("sounds", "Working");
    await expect(card).toContainText("3 cameras send sound.");
    expect(server.puts[0]).toEqual({
      config_data: {
        sounds: { enabled: true },
        cameras: {
          front_door: { sounds: { enabled: null } },
          backyard: { sounds: { listen: null } },
        },
      },
      update_topics: [
        "config/cameras/*/sounds",
        "config/cameras/front_door/sounds",
        "config/cameras/backyard/sounds",
      ],
    });

    await card.getByRole("button", { name: "Remove" }).click();
    await expect(card).toHaveCount(0);
    expect(server.puts[1].config_data).toEqual({ sounds: { enabled: false } });
  });

  test("hears a microphone as soon as it's on", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    server.microphones = { front_door: false, backyard: true };
    const builder = await openBuilder(frigateApp, server);
    const { page } = builder;
    // it's allowed to listen, but there's nothing to hear
    await expect(page.getByText(/^Looks for people\./)).toBeVisible();
    await expect(builder.card("sounds")).toHaveCount(0);

    await builder.block("Sounds").click();

    await builder.expectState("sounds", "Working");
    expect(server.puts[0].config_data).toEqual({
      cameras: { front_door: { sounds: { enabled: true } } },
    });
    await expect(
      page.getByText(/^Looks for people, and listens for sounds\./),
    ).toBeVisible();

    // a camera without a microphone doesn't mean that it's off there
    await page
      .getByRole("button", { name: "All cameras", exact: true })
      .click();
    const card = builder.card("sounds");
    await card.getByRole("button").first().click();
    await expect(card.getByRole("button", { name: "Remove" })).toBeVisible();
    await expect(
      card.getByRole("button", { name: "Use on all cameras" }),
    ).toHaveCount(0);
  });

  test("doesn't listen to a camera without sound", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    server.sound = [false];
    server.microphones = { front_door: false };
    const builder = await openBuilder(frigateApp, server);

    await builder.block("Sounds").click();

    await builder.expectState("sounds", "Not saved");
    await expect(builder.card("sounds")).toContainText(
      "This camera sends no sound",
    );
    expect(server.puts).toEqual([]);
  });

  test("says so if only the other video has sound", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    server.file.cameras.front_door = {
      ffmpeg: {
        inputs: [
          { path: "rtsp://10.0.0.1:554/main", roles: ["record"] },
          { path: "rtsp://10.0.0.1:554/sub", roles: ["detect"] },
        ],
      },
    };
    server.sound = [false, true];
    server.microphones = { front_door: false };
    const builder = await openBuilder(frigateApp, server);

    await builder.block("Sounds").click();

    await builder.expectState("sounds", "Not saved");
    await expect(builder.card("sounds")).toContainText(
      "Front Door sends sound, but not with the video that's recorded.",
    );
    expect(server.puts).toEqual([]);
  });

  test("puts a ready-made setup together by itself", async ({ frigateApp }) => {
    const builder = await openBuilder(frigateApp);

    await builder.page
      .getByRole("button", { name: /^Somebody comes to the door/ })
      .click();

    await builder.expectState("zone:", "Working");
    await builder.expectState("message:", "Your turn");
    await builder
      .card("message:")
      .getByRole("button", { name: "Yes, it's here" })
      .click();
    await expect.poll(() => builder.server.puts.length).toBe(2);
    expect(builder.server.puts[1].config_data).toMatchObject({
      messages: { rules: [{ zones: ["zone_1"] }] },
    });
  });
});

test.describe("Settings builder: where a setting comes from @medium @mobile", () => {
  test("goes back to what counts for all cameras", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    server.file.cameras.front_door = {
      record: { enabled: true, continuous: { days: 2 } },
    };
    const builder = await openBuilder(frigateApp, server);
    const card = builder.card("record");
    await card.getByRole("button").first().click();
    await expect(card).toContainText("Own setting of this camera");

    await card.getByRole("button", { name: "Same as all cameras" }).click();

    await expect(card).toContainText("Set for all cameras");
    await expect(card).toContainText("7 days");
  });

  test("shows the lines of the config file", async ({ frigateApp }) => {
    const server = new FakeBuilder();
    server.file.cameras.front_door = {
      objects: { track: ["person", "dog"] },
    };
    const builder = await openBuilder(frigateApp, server);

    await builder.page
      .getByRole("button", { name: "What stands in config.yml" })
      .click();

    await expect(builder.page.locator("pre")).toContainText("- dog");
  });
});

test.describe("Settings builder: trouble @medium", () => {
  test.use({ expectedErrors: [/500/] });

  test("says that it couldn't load the settings, and tries again", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    let isBroken = true;
    const server = new FakeBuilder();
    await frigateApp.installDefaults({});
    await server.install(page);
    await page.route("**/api/builder/settings", (route) =>
      isBroken ? route.fulfill({ status: 500 }) : route.fallback(),
    );
    await page.goto("/settings?page=builder");
    await expect(page.getByText("The settings couldn't be loaded")).toBeVisible(
      { timeout: 15_000 },
    );

    isBroken = false;
    await page.getByRole("button", { name: "Try again" }).click();

    await expect(
      page.getByRole("group", { name: "Picture of Front Door" }),
    ).toBeVisible();
  });
});

test.describe("Settings builder: viewers @medium", () => {
  test("isn't there for them", async ({ frigateApp }) => {
    await frigateApp.installDefaults({ profile: viewerProfile() });
    await frigateApp.goto("/settings?page=builder");

    await expect(
      frigateApp.page.getByRole("heading", { name: "Settings" }).first(),
    ).toBeVisible();
    await expect(
      frigateApp.page.getByRole("group", { name: "Blocks" }),
    ).toHaveCount(0);
  });
});

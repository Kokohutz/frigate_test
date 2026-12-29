/** Who finds the objects: sorted by dragging, tested with the same picture. */
import { expect, test } from "../../fixtures/frigate-test";
import { ACCOUNT, FakeWho, trialOf } from "../../helpers/who-detects";
import {
  makePlan,
  moveTo,
  type Situation,
} from "../../../src/lib/who-detects/plan";
import { peopleFound, serverLoad } from "../../../src/lib/who-detects/results";

const ALL: Situation = {
  order: ["modal", "device", "server"],
  works: { device: true, modal: true, server: true },
  modal: { live: true, unwatched: false, batches: true },
  devicesLookBack: true,
};

test.describe("Who finds the objects @medium @mobile", () => {
  test("shows everybody in order, and what follows from that", async ({
    frigateApp,
  }) => {
    const { order, plan, row } = await new FakeWho().open(frigateApp);

    await expect(row("modal")).toContainText("Not tested yet");
    expect(await order()).toEqual(["modal", "device", "server"]);
    await expect(row("modal")).toContainText("$11.20 of $30 used this month");
    await expect(row("server")).toContainText("2 processor cores, shared");
    await expect(plan).toContainText("this device does it, then this server.");
    await expect(plan).toContainText("This server finds the objects");
  });

  test("tests all with the same picture", async ({ frigateApp }) => {
    const server = new FakeWho();
    const { page, row } = await server.open(frigateApp);

    await page.getByRole("button", { name: "Test all" }).click();

    await expect(row("modal")).toContainText("Wakes up a graphics card");
    await expect(row("server")).toContainText("Testing");
    await expect(row("device")).toContainText("Found both people in");
    await expect(row("device")).toContainText("Runs on: NVIDIA GPU.");
    await expect(row("modal")).toContainText("Found both people in 96 ms.");
    await expect(row("server")).toContainText("Found both people in 21 ms.");
    expect(server.tests.sort()).toEqual(["modal", "server"]);
    await expect(page.getByText("Found by: Modal")).toBeVisible();
  });

  test("is sorted by dragging, and tested again", async ({ frigateApp }) => {
    const server = new FakeWho();
    const { page, row, order, plan } = await server.open(frigateApp);
    const handle = row("device").locator("[aria-hidden]").first();
    await handle.scrollIntoViewIfNeeded();
    const box = (await handle.boundingBox())!;
    const height = (await row("modal").boundingBox())!.height;

    await page.mouse.move(box.x + 20, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + 20, box.y + box.height / 2 - height, {
      steps: 6,
    });

    // it tells before it's dropped
    await expect(plan).toContainText("If that's too slow, Modal helps");
    expect(server.puts).toEqual([]);
    await page.mouse.up();

    await expect.poll(order).toEqual(["device", "modal", "server"]);
    await expect(row("device")).toContainText("Works");
    await expect(row("modal")).toContainText("Works");
    expect(server.puts).toEqual([
      {
        requires_restart: 0,
        config_data: {
          browser_detection: { order: ["device", "modal", "server"] },
        },
      },
    ]);
  });

  test("lets go of a row with Escape", async ({ frigateApp }) => {
    const server = new FakeWho();
    const { page, row, order } = await server.open(frigateApp);
    const handle = row("modal").locator("[aria-hidden]").first();
    await handle.scrollIntoViewIfNeeded();
    const box = (await handle.boundingBox())!;

    await page.mouse.move(box.x + 20, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + 20, box.y + box.height / 2 + 200, {
      steps: 6,
    });
    await page.keyboard.press("Escape");
    await page.mouse.up();

    expect(await order()).toEqual(["modal", "device", "server"]);
    expect(server.puts).toEqual([]);
  });

  test("is sorted with buttons, which can be undone", async ({
    frigateApp,
  }) => {
    const server = new FakeWho();
    const { page, order } = await server.open(frigateApp);
    await expect(
      page.getByRole("button", { name: "Move Modal up" }),
    ).toBeDisabled();
    await expect(
      page.getByRole("button", { name: "Move This server down" }),
    ).toBeDisabled();

    await page.getByRole("button", { name: "Move This server up" }).click();
    await expect.poll(order).toEqual(["modal", "server", "device"]);
    await page.getByRole("button", { name: "Undo" }).click();

    await expect.poll(order).toEqual(["modal", "device", "server"]);
    expect(server.file.browser_detection).toEqual({});
  });

  test("turns devices off, and on again with a test", async ({
    frigateApp,
  }) => {
    const server = new FakeWho();
    server.file.modal.enabled = false;
    const { press, row, plan } = await server.open(frigateApp);

    await press("device", "Turn off");
    await expect(row("device")).toContainText("Off");
    await expect(plan).toContainText("This server finds the objects.");
    await press("device", "Turn on and test");

    await expect(row("device")).toContainText("Found both people");
    expect(server.puts.map(({ config_data }) => config_data)).toEqual([
      { browser_detection: { enabled: false } },
      { browser_detection: { enabled: true, save: true } },
    ]);
  });

  test("the server needs a restart to turn off", async ({ frigateApp }) => {
    const server = new FakeWho();
    const { page, press, row, plan } = await server.open(frigateApp);

    await press("server", "Turn off");

    await expect(row("server")).toContainText(
      "Stops finding objects after a restart.",
    );
    await expect(plan).toContainText("Modal goes over the new recordings");
    expect(server.puts).toEqual([
      {
        requires_restart: 1,
        config_data: { browser_detection: { on_server: false } },
      },
    ]);
    await press("server", "Restart");
    await expect(page.getByRole("alertdialog")).toBeVisible();
  });

  test("tells what a weak server would have to do", async ({ frigateApp }) => {
    const server = new FakeWho();
    server.isServerOn = false;
    server.file.browser_detection.on_server = false;
    server.missing = ["avx", "avx2"];
    server.results.server = trialOf({ took: 180, cores: 1.9 });
    const { press, row, plan } = await server.open(frigateApp);
    await expect(row("server")).toContainText("2 processor cores without AVX");

    await press("server", "Test");

    await expect(row("server")).toContainText(
      "it would need up to 85% of this server. Better leave it off.",
    );
    await expect(plan).not.toContainText("server");
  });

  test("somebody who fails isn't counted on", async ({ frigateApp }) => {
    const server = new FakeWho();
    server.deviceFinds = null;
    server.results.modal = trialOf({
      state: "failed",
      found: [],
      took: null,
      problem: "login",
      message: "Token ID is malformed",
    });
    const { page, row, plan } = await server.open(frigateApp);

    await page.getByRole("button", { name: "Test all" }).click();

    await expect(row("device")).toContainText(
      "This browser couldn't run the model.",
    );
    await expect(row("modal")).toContainText(
      "Modal doesn't accept the token of the account.",
    );
    await expect(row("modal")).toContainText("Token ID is malformed");
    await expect(plan).toContainText("This server finds the objects.");
    await expect(plan).not.toContainText("Modal finds");
  });

  test("tells if only one of the people was found", async ({ frigateApp }) => {
    const server = new FakeWho();
    server.deviceFinds = 1;
    const { press, row } = await server.open(frigateApp);

    await press("device", "Test");

    await expect(row("device")).toContainText("Works, but not well");
    await expect(row("device")).toContainText("Found one of the two people");
  });

  test("shows the way to set up Modal", async ({ frigateApp }) => {
    const server = new FakeWho();
    server.accounts = [];
    const { page, row } = await server.open(frigateApp);

    await expect(row("modal")).toContainText("No account is set up yet.");
    await row("modal").getByRole("link", { name: "Set up Modal" }).click();

    await expect(
      page.getByText("Detection by a large model on a rented GPU"),
    ).toBeVisible();
  });

  test("adds up the credit of several accounts", async ({ frigateApp }) => {
    const server = new FakeWho();
    server.accounts = [ACCOUNT, { ...ACCOUNT, name: "second", spent: 0 }];
    const { row } = await server.open(frigateApp);

    await expect(row("modal")).toContainText(
      "2 accounts with up to $60 a month in all",
    );
    await expect(row("modal")).toContainText("$11.20 of $60 used");
  });

  test("local mode keeps Modal off", async ({ frigateApp }) => {
    const server = new FakeWho();
    server.isLocal = true;
    const { row, plan } = await server.open(frigateApp);

    await expect(row("modal")).toContainText("Local mode is on");
    await expect(
      row("modal").getByRole("button", { name: /Turn/ }),
    ).toHaveCount(0);
    await expect(plan).not.toContainText("Modal");
  });

  test("tells if the server doesn't answer", async ({ frigateApp }) => {
    const server = new FakeWho();
    server.hasFailed = true;
    const { page, row } = await server.open(frigateApp);
    await expect(page.getByText("The server doesn't answer.")).toBeVisible();

    server.hasFailed = false;
    await page.getByRole("button", { name: "Try again" }).click();

    await expect(row("modal")).toBeVisible();
  });

  test("fits on the screen", async ({ frigateApp }) => {
    const { page, row } = await new FakeWho().open(frigateApp);
    await page.getByRole("button", { name: "Test all" }).click();
    await expect(row("server")).toContainText("Found both people");

    const tooWide = await page.locator("[data-source], dl").evaluateAll(
      (elements) =>
        elements.filter((element) => {
          const { left, right } = element.getBoundingClientRect();
          return (
            left < 0 ||
            right > window.innerWidth ||
            element.scrollWidth > element.clientWidth + 1
          );
        }).length,
    );
    expect(tooWide).toBe(0);
  });

  test("warns about cameras that keep nothing for later", async ({
    frigateApp,
  }) => {
    const server = new FakeWho();
    const kept = {
      enabled: true,
      enabled_in_config: true,
      continuous: { days: 0 },
      motion: { days: 1 },
    };
    server.settings = {
      semantic_search: { enabled: true },
      cameras: {
        front_door: { record: kept },
        backyard: { record: kept },
        garage: { record: { ...kept, motion: { days: 0 } } },
      },
    } as typeof server.settings;
    const { page, plan, press, row } = await server.open(frigateApp);
    const warning = page.getByRole("alert");
    await expect(plan).toContainText("This server finds the objects");
    await expect(warning).toHaveCount(0);

    // as long as the server looks all the time, nothing has to be kept
    await press("server", "Turn off");

    await expect(plan).toContainText("Modal goes over the new recordings");
    await expect(warning).toContainText("could go over later: Garage.");
    await expect(
      warning.getByRole("link", { name: "What to keep" }),
    ).toHaveAttribute("href", "/settings?page=globalRecording");
    await expect(row("server")).toContainText("still runs other AI");
    expect(server.puts).toEqual([
      {
        requires_restart: 1,
        config_data: { browser_detection: { on_server: false } },
      },
    ]);
  });

  test("warns if nobody looks while nobody watches", async ({ frigateApp }) => {
    const server = new FakeWho();
    server.file.browser_detection = { on_server: false, enabled: false };
    server.file.modal = { enabled: false };
    const { page } = await server.open(frigateApp);

    await expect(page.getByRole("alert")).toContainText("nobody notices");
  });

  test("devices may show boxes without saving anything", async ({
    frigateApp,
  }) => {
    const server = new FakeWho();
    const { page, press, row } = await server.open(frigateApp);
    const save = page.getByRole("switch", { name: "Save what devices find" });
    await expect(save).toBeChecked();

    await save.click();
    await expect(row("device")).toContainText("nothing of that is saved");
    await expect(save).not.toBeChecked();
    await press("device", "Turn off");
    await expect(row("device")).not.toContainText("nothing of that is saved");
    await expect(save).toBeDisabled();
    await expect(page.getByText("First, turn on this device")).toBeVisible();

    await press("device", "Turn on and test");
    await expect(save).toBeChecked();
    expect(server.puts.map(({ config_data }) => config_data)).toEqual([
      { browser_detection: { save: false } },
      { browser_detection: { enabled: false } },
      { browser_detection: { enabled: true, save: true } },
    ]);
  });

  test("60 FPS is a switch here, which its old address leads to", async ({
    frigateApp,
  }) => {
    const server = new FakeWho();
    const { page } = await server.open(frigateApp, "systemSmoothVideo");
    const start = page.getByRole("switch", { name: "On from the start" });
    await expect(start).toBeInViewport();

    await start.click();
    await expect(start).toBeChecked();
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(start).not.toBeChecked();
    await page.getByRole("switch", { name: "60 FPS" }).click();
    await expect(start).toHaveCount(0);
    expect(server.file.smooth_video).toEqual({ enabled: false });
  });

  test("the second look is folded, and keeps what isn't saved", async ({
    frigateApp,
  }) => {
    const server = new FakeWho();
    const { page } = await server.open(frigateApp);
    const row = page.getByRole("button", { name: /^Second look/ });
    const take = page.getByRole("switch", { name: "Take a second look" });
    await expect(row).toContainText("On, for the last 7 days");
    await expect(take).toHaveCount(0);

    await row.click();
    await take.click();
    await page.getByRole("radio", { name: "Modal" }).click();
    await expect(take).toHaveCount(0);
    await page.getByRole("radio", { name: "Order and test" }).click();

    await expect(take).not.toBeChecked();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect
      .poll(() => server.puts.at(-1)?.config_data)
      .toMatchObject({ second_look: { enabled: false } });
  });
});

test.describe("What follows from the order @medium", () => {
  const planOf = (changes: Partial<Situation>) => {
    const { watched, unwatched } = makePlan({ ...ALL, ...changes });
    return [watched, unwatched];
  };

  test("while somebody watches, and while nobody does", () => {
    expect(planOf({})).toEqual(["modalThenBoth", "serverAndBatches"]);
    expect(planOf({ order: ["device", "modal", "server"] })).toEqual([
      "deviceThenBoth",
      "serverAndBatches",
    ]);
    // whoever comes after the server has nothing to do
    expect(planOf({ order: ["server", "modal", "device"] })[0]).toBe("server");
    expect(planOf({ order: ["modal", "server", "device"] })[0]).toBe(
      "modalThenServer",
    );
  });

  test("without AI on the server", () => {
    const works = { device: true, modal: true, server: false };
    expect(planOf({ works })).toEqual(["modalThenDevice", "batches"]);
    expect(planOf({ works: { ...works, modal: false } })).toEqual([
      "device",
      "later",
    ]);
    expect(
      planOf({ works: { ...works, modal: false }, devicesLookBack: false })[1],
    ).toBe("nobody");
    expect(
      planOf({ works, modal: { live: true, unwatched: true, batches: true } }),
    ).toEqual(["modalThenDevice", "modal"]);
  });

  test("moves somebody to another place", () => {
    expect(moveTo(ALL.order, "server", 0)).toEqual([
      "server",
      "modal",
      "device",
    ]);
    expect(moveTo(ALL.order, "modal", 9)).toEqual([
      "device",
      "server",
      "modal",
    ]);
  });

  test("judges what was found", () => {
    const person = [0, 0.1, 0.5, 1] as const;
    expect(
      peopleFound(
        [person, [0.5, 0, 1, 1]],
        [
          { label: "person", box: [0.02, 0.15, 0.48, 1] },
          { label: "dog", box: [0.5, 0, 1, 1] },
        ],
      ),
    ).toEqual([true, false]);
    expect(serverLoad({ took: 20, cores: 1 }, 2)).toEqual({
      share: 0.05,
      isTooMuch: false,
    });
    expect(serverLoad({ took: 1000, cores: 2 }, 2)?.share).toBe(1);
    expect(serverLoad({ took: 20, cores: null }, 2)).toBeNull();
  });
});

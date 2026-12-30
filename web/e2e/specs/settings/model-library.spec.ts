/** Finding models on the internet, trying them, and letting them look at cameras. */
import { expect, test } from "../../fixtures/frigate-test";
import { FakeLibrary, FIRE, FOUND, jobOf } from "../../helpers/model-library";
import {
  newThings,
  startDraft,
  toLabel,
} from "../../../src/lib/model-library/draft";
import type { LibraryModelConfig } from "../../../src/types/modelLibrary";

const TOPICS = ["config/cameras/*/objects", "config/cameras/*/review"];
const USED: LibraryModelConfig = {
  enabled: true,
  things: [{ number: 0, label: "fire" }],
  cameras: [],
  min_score: 0.5,
  alerts: true,
};

test.describe("The model library @medium @mobile", () => {
  test("goes from a word to a model that is ready", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    const { page, search, button, row, job } = await server.open(frigateApp);
    await expect(page.getByText("None yet. Search below")).toBeVisible();

    await search("fire");
    await expect(page.getByText("by someone, apache-2.0")).toContainText(
      "12,345 downloads, one like",
    );
    await button("Look closer at someone/fire").click();
    await expect(page.getByText("What it finds: Fire, Smoke")).toBeVisible();
    await button("Download").click();
    await expect(job).toContainText("Downloading, 3 of 12 MB");
    await expect(button(/Is being downloaded/)).toBeDisabled();
    expect(server.requests).toEqual([
      "GET /search?hub=huggingface&words=fire&page=0",
      "GET /describe?hub=huggingface&id=someone/fire",
      "POST /download",
    ]);

    server.advance({ step: "check", done: 0 });
    await expect(job).toContainText("Finds out how to use it…");
    server.advance({ step: "done", model: FIRE.id }, FIRE);

    await expect(page.getByText("Fire and smoke is ready")).toBeVisible();
    await expect(row).toContainText("Finds Fire, Smoke, and Person");
    await expect(row).toContainText("Hugging Face, 12 MB. Not in use yet");
    await expect(page.getByText("Already in your models")).toBeVisible();
    await expect(job).toHaveCount(0);
    await button("Try it").click();
    await expect(
      page.getByRole("heading", { name: "Try it on this device" }),
    ).toBeVisible();
  });

  test("shows what a model finds, and turns it on", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    server.models = [FIRE];
    const { page, button, boxes, row } = await server.open(frigateApp);
    await button("Try it and turn it on").click();
    const result = page.getByTestId("trial-result");

    await expect(result).toContainText(
      "Found 2 things in 12 ms, on the graphics card.",
    );
    await expect(result).toContainText("nearly sure enough about one more");
    await expect(boxes).toHaveCount(2);

    // the boxes follow the slider at once
    const slider = page.getByRole("slider");
    await slider.focus();
    await slider.press("ArrowLeft");
    await slider.press("ArrowLeft");
    await expect(boxes).toHaveCount(3);
    await expect(boxes.filter({ hasText: "Smoke 44%" })).toBeVisible();

    // people are found without it
    await expect(button("Person")).toHaveCount(0);
    await expect(
      page.getByText("Frigate finds these without this model: Person"),
    ).toBeVisible();
    await button("Smoke").click();
    await button("All cameras").click();
    await expect(button("Turn on")).toBeDisabled();
    await expect(page.getByText("Choose at least one camera.")).toBeVisible();
    await button("Backyard").last().click();
    await button("Turn on").click();

    await expect(row).toContainText("Looks at Backyard when something moves");
    await expect(row).toContainText("Finds Fire");
    expect(server.puts).toEqual([
      {
        requires_restart: 0,
        update_topics: TOPICS,
        config_data: {
          model_library: {
            models: {
              fire: { ...USED, cameras: ["backyard"], min_score: 0.4 },
            },
          },
        },
      },
    ]);

    await button("Undo").click();
    await expect(row).toContainText("Not in use yet");
  });

  test("asks for names if the file has none", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    server.models = [{ ...FIRE, is_named: false }];
    const { page, button, boxes } = await server.open(frigateApp);
    await button("Try it and turn it on").click();

    await expect(boxes.filter({ hasText: "Thing 0 82%" })).toBeVisible();
    await expect(button("Turn on")).toBeDisabled();
    const name = page.getByRole("textbox", { name: "Thing 0" });
    await name.fill("Big Fire!");
    await name.blur();
    await expect(name).toHaveValue("big_fire");
    await expect(boxes.filter({ hasText: "Big Fire 82%" })).toBeVisible();
    await button("Turn on").click();

    await expect
      .poll(() => server.used.fire?.things)
      .toEqual([{ number: 0, label: "big_fire" }]);
  });

  test("tells when nobody can run it", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    server.models = [FIRE];
    server.used = { fire: { ...USED } };
    server.helpers = { fire: 0 };
    const { page, row, button } = await server.open(frigateApp);

    await expect(row).toContainText("Looks at all cameras");
    await expect(row).toContainText("Nobody can run it right now.");
    await expect(
      row.getByRole("link", { name: "What it found" }),
    ).toHaveAttribute("href", /\/explore\?labels=fire$/);

    await page.getByRole("switch", { name: "Use Fire and smoke" }).click();
    await expect(row).toContainText("12 MB. Off");
    await expect(row).not.toContainText("Nobody can run it");
    expect(server.puts[0].config_data).toEqual({
      model_library: { models: { fire: { enabled: false } } },
    });

    await button("Delete Fire and smoke").click();
    await button("Delete").click();
    await expect(row).toHaveCount(0);
    expect(server.puts[1].config_data).toEqual({
      model_library: { models: { fire: null } },
    });
    expect(server.requests).toEqual(["DELETE /fire"]);
  });

  test("says so if this device can't run it", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    server.models = [FIRE];
    server.findings = null;
    const { page, button } = await server.open(frigateApp);
    await button("Try it and turn it on").click();

    await expect(
      page.getByText("This device can't run the model."),
    ).toBeVisible();
    await expect(page.getByText("No such operator: Abc")).toBeVisible();
    // others may be able to
    await expect(button("Turn on")).toBeEnabled();
  });

  test("lets only Modal convert, and says what's missing", async ({
    frigateApp,
  }) => {
    const server = new FakeLibrary();
    server.converterProblem = "no_converter";
    server.found = [{ ...FOUND, formats: ["pytorch"], license: null }];
    server.files = [server.files[1]];
    const { page, search, button } = await server.open(frigateApp);
    await search("fire");
    await expect(page.getByText("Gets converted")).toBeVisible();
    await button("Look closer at someone/fire").click();

    await expect(page.getByText("only Modal can do")).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Set up Modal" }),
    ).toHaveAttribute("href", /page=systemModal$/);
    await expect(button("Download")).toBeDisabled();
    await expect(page.getByText("Phones can't run models")).toBeVisible();
    await expect(page.getByText("Its makers don't say")).toBeVisible();
  });

  test("asks for the login right where it's missing", async ({
    frigateApp,
  }) => {
    const server = new FakeLibrary();
    server.found = [{ ...FOUND, hub: "roboflow", title: "Hard hats" }];
    const { page, search, button } = await server.open(frigateApp);
    await page.getByRole("radio", { name: "Roboflow" }).click();
    await page.getByLabel("API key for Roboflow").fill(" secret ");
    await button("Save and go on").click();

    await expect
      .poll(() => server.puts.map(({ config_data }) => config_data))
      .toEqual([{ model_library: { roboflow_key: "secret" } }]);
    await search("helmet");
    await expect(button("Look closer at Hard hats")).toBeVisible();
    expect(server.requests.at(-1)).toBe(
      "GET /search?hub=roboflow&words=helmet&page=0",
    );
  });

  test("explains what goes wrong", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    server.problem = { problem: "offline", detail: "Timed out" };
    server.jobs = [
      jobOf({ step: "failed", problem: "classifies", detail: "resnet" }),
    ];
    const { page, button, job } = await server.open(frigateApp);
    await expect(job).toContainText("It says what a whole picture shows");
    await expect(job).toContainText("resnet");

    await button("Fire and smoke").click();
    await expect(
      page.getByText("The server can't reach the site."),
    ).toBeVisible();
    server.problem = null;
    server.found = [];
    await button("Try again").last().click();
    await expect(
      page.getByText("Hugging Face has nothing for “fire”."),
    ).toBeVisible();

    await button("Remove from the list").click();
    await expect(job).toHaveCount(0);
  });

  test("takes a file of one's own", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    const { page, job } = await server.open(frigateApp);
    await page.locator("input[type=file]").setInputFiles({
      name: "x.onnx",
      mimeType: "application/octet-stream",
      buffer: Buffer.from("x"),
    });

    await expect(job).toContainText("Finds out how to use it…");
    expect(server.requests).toEqual(["POST /upload"]);
  });

  test("offers no downloads in local mode", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    server.isBlocked = true;
    server.models = [FIRE];
    const { page, row } = await server.open(frigateApp);
    await expect(page.getByText("Local mode is on")).toBeVisible();
    await expect(row).toBeVisible();
    await expect(page.getByRole("searchbox", { name: "found" })).toHaveCount(0);
  });

  test("can be loaded again after a failure", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    server.hasFailed = true;
    const { page, button } = await server.open(frigateApp);
    await expect(page.getByText("The server doesn't answer.")).toBeVisible();
    server.hasFailed = false;
    await button("Try again").click();
    await expect(
      page.getByRole("heading", { name: "Your models" }),
    ).toBeVisible();
  });

  test("nothing sticks out, with long names either", async ({ frigateApp }) => {
    const server = new FakeLibrary();
    const long = "Averyverylongnamethatsomebodygavetotheirmodel".repeat(3);
    server.models = [
      {
        ...FIRE,
        title: long,
        finds: Array.from({ length: 60 }, (_, i) => ({
          number: i,
          name: i ? `Thing number ${i}` : long,
          label: `thing_${i}`,
        })),
      },
    ];
    server.jobs = [jobOf({ title: long, step: "failed", problem: "split" })];
    server.found = [{ ...FOUND, title: long, author: long }];
    const { page, search, button } = await server.open(frigateApp);
    await search("fire");
    await button(`Look closer at ${long}`).click();
    await expect(page.getByText("What it finds: Fire, Smoke")).toBeVisible();

    const sticksOut = () =>
      page.evaluate(() =>
        [...document.querySelectorAll<HTMLElement>("section, section *")]
          .filter(
            (element) =>
              element.getBoundingClientRect().right > window.innerWidth + 1 &&
              !element.closest(".overflow-x-auto"),
          )
          .map(({ className }) => className),
      );
    expect(await sticksOut()).toEqual([]);
    await button("Try it and turn it on").click();
    await expect(page.getByTestId("trial-result")).toBeVisible();
    expect(await sticksOut()).toEqual([]);

    // with that many, they can be searched
    await expect(page.getByText("Nothing chosen yet")).toBeVisible();
    await page
      .getByRole("searchbox", { name: "Search these things" })
      .fill("number 42");
    await button("Thing number 42").click();
    await expect(page.getByText("Chosen: Thing number 42")).toBeVisible();
  });
});

test.describe("What to look for", () => {
  test("labels fit into addresses", () => {
    expect(toLabel("  Hard Hat (yellow)! ")).toBe("hard_hat_yellow");
    expect(toLabel("Schutzhelm-Träger")).toBe("schutzhelm-träger");
    expect(toLabel("a".repeat(19) + " b")).toBe("a".repeat(19));
    expect(toLabel("--")).toBe("");
  });

  test("starts with what's new", () => {
    const known = new Set(["person"]);
    expect(newThings(FIRE, known).map(({ label }) => label)).toEqual([
      "fire",
      "smoke",
    ]);
    expect(startDraft(FIRE, known).labels).toEqual({ 0: "fire", 1: "smoke" });
    expect(startDraft(FIRE, known, USED).labels).toEqual({ 0: "fire" });
    // nobody wants all of these
    const finds = Array.from({ length: 80 }, (_, number) => ({
      number,
      name: `${number}`,
      label: `thing_${number}`,
    }));
    expect(startDraft({ ...FIRE, finds }, known).labels).toEqual({});
  });
});

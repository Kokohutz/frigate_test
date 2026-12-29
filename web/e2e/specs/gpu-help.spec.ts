/**
 * What the web app says when the browser doesn't let it use the GPU. The browsers of the
 * tests have none, so stand-ins play the ones that people have.
 */
import { test, expect } from "../fixtures/frigate-test";
import type { FrigateApp } from "../fixtures/frigate-test";
import { MODELS } from "../helpers/device-detection";
import { gpuNameOf } from "../../src/lib/gpu/trouble";

const LINUX =
  "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36";
const NVIDIA =
  "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 2070 SUPER/PCIe/SSE2, OpenGL 4.5.0)";
const HIDDEN = "draws this page with your NVIDIA GeForce RTX 2070 SUPER, but";

const makeWorker = (failure: string, message: string) => `
  self.onmessage = ({ data }) => {
    if (data.type !== "load") {
      self.postMessage({ type: "detected", id: data.id, detections: [], runTime: 30 });
    } else if (data.device === "gpu") {
      self.postMessage({
        type: "load-failed", failure: "${failure}", message: "${message}",
      });
    } else {
      const device = { kind: "cpu", vendor: null, half: false, size: null, deviation: null };
      self.postMessage({ type: "loaded", device });
    }
  };
`;
const HANGING_WORKER = `
  self.onmessage = ({ data }) => {
    if (data.type === "load" && data.device === "gpu") {
      throw new Error("The driver crashed");
    }
    const device = { kind: "cpu", vendor: null, half: false, size: null, deviation: null };
    self.postMessage({ type: "loaded", device });
  };
`;

type Setup = { worker: string; userAgent?: string; renderer?: string };

async function openDetails(
  frigateApp: FrigateApp,
  { worker, userAgent = LINUX, renderer = NVIDIA }: Setup,
) {
  const { page } = frigateApp;
  await page.addInitScript(
    ({ userAgent, renderer }) => {
      Object.defineProperty(navigator, "userAgent", { get: () => userAgent });
      const getContext = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (
        this: HTMLCanvasElement,
        ...args: Parameters<typeof getContext>
      ) {
        return args[0] === "webgl2"
          ? { getExtension: () => null, getParameter: () => renderer }
          : getContext.apply(this, args);
      } as typeof getContext;
    },
    { userAgent, renderer },
  );
  await page.route("**/api/browser_detection/models", (route) =>
    route.fulfill({ json: MODELS }),
  );
  await page.route("**/assets/detection.worker*.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: worker }),
  );
  await page.routeWebSocket("**/api/browser_detection/work", () => undefined);
  await frigateApp.goto("/");
  await page.getByTestId("device-detection-chip").first().click();
  return page.getByRole("dialog");
}

test.describe("Without access to the GPU @high @mobile", () => {
  test("says why, and how to turn it on with Linux", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const details = await openDetails(frigateApp, {
      worker: makeWorker("no-gpu", "requestAdapter() returned null"),
    });
    await expect(details).toContainText("Runs on");
    await expect(details).toContainText("Why not the GPU?");
    await expect(details).toContainText(HIDDEN);
    await expect(details).toBeInViewport({ ratio: 1 });

    await details.getByRole("button", { name: "What helps" }).click();
    const help = page.getByRole("dialog", { name: "Let the browser use" });
    await expect(help).toContainText(HIDDEN);
    await expect(help).toContainText("Log in with Wayland");
    await expect(help).toContainText("chrome://flags/#enable-vulkan");
    await expect(help).toContainText("chrome://flags/#default-angle-vulkan");
    await expect(help).toContainText("--use-angle=vulkan");
    await expect(help).toBeInViewport({ ratio: 1 });
    // nothing sticks out at the side
    expect(
      await help.evaluate(
        (element) => element.scrollWidth - element.clientWidth,
      ),
    ).toBe(0);

    await help.getByText("Details to pass on").click();
    await expect(help).toContainText("Message: requestAdapter() returned null");
    await expect(help.getByRole("link")).toHaveAttribute(
      "href",
      /guides\/viewing-devices#if-the-gpu-isnt-used$/,
    );
    await page.keyboard.press("Escape");
    await expect(help).toHaveCount(0);
  });

  test("other GPUs aren't told about Wayland", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const details = await openDetails(frigateApp, {
      worker: makeWorker("software", "swiftshader"),
      renderer: "ANGLE (AMD, AMD Radeon RX 6600 (radeonsi), OpenGL ES 3.2)",
    });
    await expect(details).toContainText("a GPU that the CPU simulates");
    await details.getByRole("button", { name: "What helps" }).click();
    const help = page.getByRole("dialog", { name: "Let the browser use" });
    await expect(help).toContainText("chrome://flags/#enable-vulkan");
    await expect(help).not.toContainText("Wayland");
  });

  test("notices when the browser doesn't use a GPU for anything", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const details = await openDetails(frigateApp, {
      worker: makeWorker("no-gpu", "null"),
      renderer:
        "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device), SwiftShader)",
    });
    await expect(details).toContainText("doesn't use a GPU at all");
    await details.getByRole("button", { name: "What helps" }).click();
    await expect(
      page.getByRole("dialog", { name: "Let the browser use" }),
    ).toContainText("Turn on graphics acceleration");
  });

  test("a GPU that fails a test is remembered, until it gets another try", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const details = await openDetails(frigateApp, {
      worker: makeWorker("wrong", "off by 0.5"),
    });
    await expect(details).toContainText("gave wrong answers in a test");

    await page.reload();
    await page.getByTestId("device-detection-chip").first().click();
    await expect(details).toContainText("gave wrong answers in a test");

    await details.getByRole("button", { name: "Try again" }).click();
    await expect(details).toContainText("gave wrong answers in a test");
  });

  test("the CPU goes on when the GPU can't even be started", async ({
    frigateApp,
  }) => {
    const details = await openDetails(frigateApp, { worker: HANGING_WORKER });
    await expect(details).toContainText("couldn't be started on the GPU");
    await expect(details).toContainText("CPU");
  });
});

test("finds the names of GPUs in what browsers tell", () => {
  for (const [renderer, name] of [
    [NVIDIA, "NVIDIA GeForce RTX 2070 SUPER"],
    [
      "ANGLE (Intel, Intel(R) UHD Graphics 620 (0x00005917) Direct3D11 vs_5_0 ps_5_0, D3D11)",
      "Intel(R) UHD Graphics 620",
    ],
    [
      "ANGLE (NVIDIA, Vulkan 1.4.312 (NVIDIA NVIDIA GeForce RTX 2070 SUPER (0x00001E84)), NVIDIA)",
      "NVIDIA NVIDIA GeForce RTX 2070 SUPER",
    ],
    [
      "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)",
      "Apple M2",
    ],
    ["NVIDIA GeForce GTX 980, or similar", "NVIDIA GeForce GTX 980"],
    ["Adreno (TM) 740", "Adreno (TM) 740"],
  ]) {
    expect(gpuNameOf(renderer)).toBe(name);
  }
});

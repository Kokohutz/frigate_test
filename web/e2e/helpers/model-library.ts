/** Plays the server for the model library, and the worker that runs the models. */
import type { Page } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import { configFactory } from "../fixtures/mock-data/config";
import type { LibraryFinding } from "../../src/lib/model-library/decode";
import type {
  FoundModel,
  LibraryModel,
  LibraryModelConfig,
  ModelFile,
  ModelJob,
  ModelLibraryStatus,
  ModelProblem,
  ModelSite,
} from "../../src/types/modelLibrary";
import { PLACEHOLDER_PNG } from "./api-mocker";
import { keepModel, openPage } from "./device-detection";

const thing = (number: number, name: string) => ({
  number,
  name,
  label: name.toLowerCase().replaceAll(" ", "_"),
});

export const FIRE: LibraryModel = {
  id: "fire",
  title: "Fire and smoke",
  source: "huggingface",
  source_id: "someone/fire",
  url: "https://huggingface.co/someone/fire",
  license: "apache-2.0",
  file: "best.onnx",
  is_converted: false,
  version: "1",
  size: 12 * 1024 * 1024,
  added_at: 1,
  finds: [thing(0, "Fire"), thing(1, "Smoke"), thing(2, "Person")],
  is_named: true,
};

export const FOUND: FoundModel = {
  hub: "huggingface",
  id: "someone/fire",
  title: "someone/fire",
  author: "someone",
  url: "https://huggingface.co/someone/fire",
  license: "apache-2.0",
  downloads: 12345,
  likes: 1,
  formats: ["onnx", "pytorch"],
  pictures: null,
};

const FILES: ModelFile[] = [
  { name: "best.onnx", format: "onnx", size: 12 * 1024 * 1024 },
  { name: "weights/best.pt", format: "pytorch", size: 80 * 1024 * 1024 },
];

export const FINDINGS: LibraryFinding[] = [
  { number: 0, score: 0.82, box: [0.1, 0.3, 0.3, 0.7] },
  { number: 1, score: 0.44, box: [0.5, 0.1, 0.9, 0.5] },
  { number: 2, score: 0.9, box: [0.6, 0.4, 0.7, 0.9] },
];

const makeWorker = (findings: LibraryFinding[] | null) => `
  self.onmessage = ({ data: { number } }) =>
    self.postMessage({
      number,
      response: ${
        findings
          ? `{ type: "found", runTime: 12, device: "gpu",
               findings: ${JSON.stringify(findings)} }`
          : `{ type: "unfit", message: "No such operator: Abc" }`
      },
    });
`;

const DETECTION_WORKER = `
  self.onmessage = () =>
    self.postMessage({ type: "load-failed", failure: "load", message: "No model" });
`;

export function jobOf(changes: Partial<ModelJob> = {}): ModelJob {
  return {
    id: "job",
    source: "huggingface",
    source_id: FIRE.source_id,
    file: "best.onnx",
    title: FIRE.title,
    needs_conversion: false,
    step: "download",
    done: 3 * 1024 * 1024,
    total: 12 * 1024 * 1024,
    problem: null,
    detail: "",
    model: null,
    ...changes,
  };
}

type Put = {
  requires_restart: number;
  update_topics: string[];
  config_data: Record<string, unknown>;
};

export class FakeLibrary {
  models: LibraryModel[] = [];
  jobs: ModelJob[] = [];
  used: Record<string, LibraryModelConfig> = {};
  helpers: Record<string, number> = {};
  converterProblem: ModelProblem | null = null;
  logins: Record<ModelSite, boolean> = {
    huggingface: false,
    kaggle: false,
    roboflow: false,
  };
  isBlocked = false;
  found: FoundModel[] = [FOUND];
  files = FILES;
  /** What goes wrong at the sites. */
  problem: { problem: ModelProblem; detail: string } | null = null;
  /** What this device finds, null if it can't run the model. */
  findings: LibraryFinding[] | null = FINDINGS;
  hasFailed = false;
  puts: Put[] = [];
  /** What was asked for, without looking at how things are. */
  requests: string[] = [];

  /** The download is over, or got further. */
  advance(changes: Partial<ModelJob>, model?: LibraryModel) {
    this.jobs = [jobOf({ ...this.jobs[0], ...changes })];

    if (model) {
      this.models = [model];
    }
  }

  private get status(): ModelLibraryStatus {
    const { huggingface, kaggle, roboflow } = this.logins;
    return {
      models: this.models,
      jobs: this.jobs,
      helpers: this.helpers,
      converter_problem: this.converterProblem,
      sites: {
        huggingface: { has_login: huggingface },
        kaggle: { has_login: kaggle },
        roboflow: { has_login: roboflow },
      },
      is_blocked: this.isBlocked,
    };
  }

  async install(page: Page) {
    await page.route("**/api/config", (route) => {
      const config = configFactory();
      return route.fulfill({
        json: {
          ...config,
          models: config.models.map((model) => ({
            ...model,
            labelmap: { 0: "person", 2: "car" },
          })),
          model_library: { models: this.used },
        },
      });
    });
    await page.route("**/api/*/latest.*", (route) =>
      route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
    );
    await page.route("**/assets/library.worker*.js", (route) =>
      route.fulfill({
        contentType: "text/javascript",
        body: makeWorker(this.findings),
      }),
    );
    await page.route("**/api/config/set", async (route) => {
      const { requires_restart, update_topics, config_data } = route
        .request()
        .postDataJSON();
      this.puts.push({ requires_restart, update_topics, config_data });
      const undo: Record<string, unknown> = {};

      for (const [id, change] of Object.entries(
        config_data.model_library?.models ?? {},
      ) as [string, LibraryModelConfig | null][]) {
        undo[id] = this.used[id] ?? null;

        if (change) {
          this.used[id] = { ...this.used[id], ...change };
        } else {
          delete this.used[id];
        }
      }

      if (config_data.model_library?.roboflow_key) {
        this.logins.roboflow = true;
      }

      await route.fulfill({
        json: { success: true, undo: { model_library: { models: undo } } },
      });
    });
    await page.route("**/api/model_library**", (route) =>
      this.hasFailed
        ? route.fulfill({ status: 500, json: {} })
        : route.fulfill({ json: this.status }),
    );
    await page.route("**/api/model_library/**", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname.split("/model_library")[1];
      this.requests.push(
        `${request.method()} ${path}${decodeURIComponent(url.search)}`,
      );
      const refuse = () =>
        route.fulfill({ json: { success: false, ...this.problem } });

      if (request.method() === "DELETE") {
        this.jobs = this.jobs.filter(({ id }) => path !== `/jobs/${id}`);
        this.models = this.models.filter(({ id }) => path !== `/${id}`);
        return route.fulfill({ json: { success: true } });
      }

      if (path !== "/upload" && this.problem) {
        return refuse();
      }

      switch (path) {
        case "/search":
          return route.fulfill({
            json: { success: true, models: this.found, has_more: false },
          });
        case "/describe":
          return route.fulfill({
            json: {
              success: true,
              model: this.found[0],
              files: this.files,
              finds: ["Fire", "Smoke"],
            },
          });
        default:
          this.jobs = [
            jobOf(
              path === "/upload"
                ? { source: "upload", source_id: "x.onnx", step: "check" }
                : { file: request.postDataJSON().file },
            ),
          ];
          return route.fulfill({ json: { success: true, job: this.jobs[0] } });
      }
    });
  }

  async open(app: FrigateApp, address = "modelLibrary") {
    await keepModel(app.page);
    await openPage(app, `/settings?page=${address}`, {
      worker: DETECTION_WORKER,
      mock: (page) => this.install(page),
    });
    const { page } = app;
    const button = (name: string | RegExp) =>
      page.getByRole("button", { name, exact: typeof name === "string" });
    return {
      page,
      button,
      row: page.locator("[data-model]"),
      job: page.locator("[data-job]"),
      boxes: page.locator("[data-finding]"),
      search: async (words: string) => {
        await page
          .getByRole("searchbox", { name: "What should be found?" })
          .fill(words);
        await button("Search").click();
      },
    };
  }
}

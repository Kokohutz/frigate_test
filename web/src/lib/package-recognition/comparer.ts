/** Lets this device find out what has changed while somebody was there. */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import { WorkerCalls } from "@/lib/workerCalls";
import type { CompareRequest, CompareResponse, PictureModel } from "./protocol";

/** The first answer may have to download the model, which is 97 MB. */
const PATIENCE = 600_000;
/** How long the model stays in memory after the last answer. */
const KEEP_READY = 60_000;

class PictureComparer {
  private model: Promise<PictureModel> | null = null;
  private readonly calls = new WorkerCalls<CompareRequest, CompareResponse>({
    start: () =>
      new Worker(new URL("./comparer.worker.ts", import.meta.url), {
        type: "module",
      }),
    patience: PATIENCE,
    keepReady: KEEP_READY,
  });

  /** What the server has at the moment. */
  getModel(): Promise<PictureModel> {
    if (!this.model) {
      this.model = axios
        .get<PictureModel>("pictures/model")
        .then(({ data }) => data);
      this.model.catch(() => this.forgetModel());
    }

    return this.model;
  }

  /** The server may have got another one. */
  forgetModel(): void {
    this.model = null;
  }

  /** @param visit Just as it has come from the server. It can't be used afterwards */
  async compare(visit: ArrayBuffer): Promise<CompareResponse> {
    return this.calls.ask(
      {
        model: await this.getModel(),
        baseUrl: new URL(`${baseUrl}browser_models/`, window.location.href)
          .href,
        visit,
      },
      [visit],
    );
  }

  /** Free the memory. */
  stop(): void {
    this.calls.stop();
  }
}

export const pictureComparer = new PictureComparer();

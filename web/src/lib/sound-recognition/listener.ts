/** Lets this device recognize sounds. */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import { WorkerCalls } from "@/lib/workerCalls";
import {
  ListenRequest,
  ListenResponse,
  SoundClasses,
  SoundLimits,
  SoundModel,
} from "./protocol";

/** The first answer has to download the model, which is 7 MB, and its runtime. */
const PATIENCE = 180_000;
/** How long the model stays in memory after the last answer. */
const KEEP_READY = 120_000;

class SoundListener {
  private model: Promise<SoundModel> | null = null;
  private readonly calls = new WorkerCalls<ListenRequest, ListenResponse>({
    start: () =>
      new Worker(new URL("./listener.worker.ts", import.meta.url), {
        type: "module",
      }),
    patience: PATIENCE,
    keepReady: KEEP_READY,
  });

  /** What the server has at the moment. */
  getModel(): Promise<SoundModel> {
    if (!this.model) {
      this.model = axios
        .get<SoundModel>("sounds/model")
        .then(({ data }) => data);
      this.model.catch(() => this.forgetModel());
    }

    return this.model;
  }

  /** The server may have got another one. */
  forgetModel(): void {
    this.model = null;
  }

  /**
   * @param samples At the model's rate. They are gone afterwards
   * @param classes Which of the model's classes belong to each sound
   * @param limits From which likelihood on each sound counts, for those that somebody
   *   wants to know
   */
  async listen(
    samples: Float32Array,
    classes: SoundClasses,
    limits: SoundLimits,
  ): Promise<ListenResponse> {
    return this.calls.ask(
      {
        model: await this.getModel(),
        baseUrl: new URL(`${baseUrl}browser_models/`, window.location.href)
          .href,
        samples,
        classes,
        limits,
      },
      [samples.buffer],
    );
  }
}

export const soundListener = new SoundListener();

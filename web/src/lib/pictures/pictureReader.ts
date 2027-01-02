/** Lets this device find out what pictures show. */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import { WorkerCalls } from "@/lib/workerCalls";
import type {
  Meanings,
  PictureModel,
  PictureRequest,
  PictureResponse,
  Places,
  Task,
} from "./protocol";

/** The first answer may have to download the model, which is 97 MB. */
const PATIENCE = 600_000;
/** How long the model stays in memory after the last answer. */
const KEEP_READY = 60_000;

class PictureReader {
  private model: Promise<PictureModel> | null = null;
  /** What it's needed for at the moment. */
  private readonly users = new Set<object>();
  private readonly calls = new WorkerCalls<
    PictureRequest,
    PictureResponse<Places | Meanings>
  >({
    start: () =>
      new Worker(new URL("./picture.worker.ts", import.meta.url), {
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

  /**
   * Find what has changed while somebody was there.
   *
   * @param visit Just as it has come from the server. It can't be used afterwards
   */
  compare(user: object, visit: ArrayBuffer): Promise<PictureResponse<Places>> {
    return this.ask(user, { visit }, visit);
  }

  /**
   * Tell what pictures show.
   *
   * @param pictures Just as they have come from the server. They can't be used afterwards
   */
  describe(
    user: object,
    pictures: ArrayBuffer,
  ): Promise<PictureResponse<Meanings>> {
    return this.ask(user, { pictures }, pictures);
  }

  private async ask<T extends Places | Meanings>(
    user: object,
    task: Task,
    message: ArrayBuffer,
  ): Promise<PictureResponse<T>> {
    this.users.add(user);
    const answer = await this.calls.ask(
      {
        ...task,
        model: await this.getModel(),
        baseUrl: new URL(`${baseUrl}browser_models/`, window.location.href)
          .href,
      },
      [message],
    );
    return answer as PictureResponse<T>;
  }

  /** Free the memory, unless it's still needed for something else. */
  stop(user: object): void {
    if (this.users.delete(user) && this.users.size === 0) {
      this.calls.stop();
    }
  }
}

export const pictureReader = new PictureReader();

/** Lets this device read license plates. */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import type { Box } from "@/lib/browser-detection/boxes";
import type { Picture } from "@/lib/browser-detection/detector";
import { WorkerCalls } from "@/lib/workerCalls";
import { PlateModels, ReadRequest, ReadResponse } from "./protocol";

/** The first answer has to download the models, which are 6 MB. */
const PATIENCE = 180_000;
/** How long the models stay in memory after the last answer. */
const KEEP_READY = 120_000;

class PlateReader {
  private models: Promise<PlateModels> | null = null;
  private readonly calls = new WorkerCalls<ReadRequest, ReadResponse>({
    start: () =>
      new Worker(new URL("./reader.worker.ts", import.meta.url), {
        type: "module",
      }),
    patience: PATIENCE,
    keepReady: KEEP_READY,
  });

  /** What the server has at the moment. */
  getModels(): Promise<PlateModels> {
    if (!this.models) {
      this.models = axios
        .get<PlateModels>("plates/models")
        .then(({ data }) => data);
      this.models.catch(() => this.forgetModels());
    }

    return this.models;
  }

  /** The server may have got other ones. */
  forgetModels(): void {
    this.models = null;
  }

  /**
   * @param picture Closed afterwards
   * @param vehicle Where the vehicle is in it
   * @param everything Where vehicles are in it, whether that includes this one or not
   */
  async read(
    picture: Picture,
    vehicle: Box,
    everything: Box[],
  ): Promise<ReadResponse> {
    let models: PlateModels;

    try {
      models = await this.getModels();
    } catch (error) {
      picture.close();
      throw error;
    }

    return this.calls.ask(
      {
        models,
        baseUrl: new URL(`${baseUrl}browser_models/`, window.location.href)
          .href,
        picture,
        vehicle,
        everything,
      },
      [picture],
    );
  }
}

export const plateReader = new PlateReader();

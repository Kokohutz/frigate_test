/** Lets this device describe people with numbers. */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import type { Box } from "@/lib/browser-detection/boxes";
import type { Picture } from "@/lib/browser-detection/detector";
import { WorkerCalls } from "@/lib/workerCalls";
import { DescribeRequest, DescribeResponse, PeopleModels } from "./protocol";

/** The first answer has to download the models, which are 14 MB. */
const PATIENCE = 180_000;
/** How long the models stay in memory after the last answer. */
const KEEP_READY = 120_000;

class Describer {
  private models: Promise<PeopleModels> | null = null;
  private readonly calls = new WorkerCalls<DescribeRequest, DescribeResponse>({
    start: () =>
      new Worker(new URL("./describer.worker.ts", import.meta.url), {
        type: "module",
      }),
    patience: PATIENCE,
    keepReady: KEEP_READY,
  });

  /** What the server has at the moment. */
  getModels(): Promise<PeopleModels> {
    if (!this.models) {
      this.models = axios
        .get<PeopleModels>("people/models")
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
   * @param box Where somebody is in it
   * @param everybody Where people are in it, whether that includes them or not
   * @param needsFace Their clothes are of no interest if nobody can see their face
   */
  async describe(
    picture: Picture,
    box: Box,
    everybody: Box[],
    needsFace = false,
  ): Promise<DescribeResponse> {
    return this.calls.ask(
      {
        models: await this.getModels(),
        baseUrl: new URL(`${baseUrl}browser_models/`, window.location.href)
          .href,
        picture,
        box,
        everybody,
        needsFace,
      },
      [picture],
    );
  }
}

export const describer = new Describer();

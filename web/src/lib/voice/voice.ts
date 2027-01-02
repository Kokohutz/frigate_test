/** Lets this device say sentences. */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import { WorkerCalls } from "@/lib/workerCalls";
import type { SpeakRequest, SpeakResponse, VoiceModel } from "./protocol";

/** The first answer has to download the voice, and its runtime. */
const PATIENCE = 180_000;
/** How long the voice stays in memory after the last answer. */
const KEEP_READY = 120_000;
/** How many sentences are kept, as most are said again or were listened to first. */
const MOST_KEPT = 20;

export type Speech = {
  /** From -1 to 1. */
  samples: Float32Array<ArrayBuffer>;
  /** Samples per second. */
  rate: number;
};

class VoiceMaker {
  private model: Promise<VoiceModel> | null = null;
  private readonly kept = new Map<string, Promise<Speech | null>>();
  private readonly calls = new WorkerCalls<SpeakRequest, SpeakResponse>({
    start: () =>
      new Worker(new URL("./voice.worker.ts", import.meta.url), {
        type: "module",
      }),
    patience: PATIENCE,
    keepReady: KEEP_READY,
  });

  /** @returns Null if there's nothing in the text that the voice can say */
  say(text: string, voice: string): Promise<Speech | null> {
    const key = `${voice} ${text}`;
    const speech = this.kept.get(key) ?? this.make(text, voice);
    // the latest one is the last to go
    this.kept.delete(key);
    this.kept.set(key, speech);

    if (this.kept.size > MOST_KEPT) {
      this.kept.delete(this.kept.keys().next().value!);
    }

    speech.catch(() => this.kept.delete(key));
    return speech;
  }

  private async make(text: string, voice: string): Promise<Speech | null> {
    const model = await this.getModel();
    const { samples } = await this.calls.ask({
      model,
      baseUrl: new URL(`${baseUrl}browser_models/`, window.location.href).href,
      text,
      voice,
    });
    return samples && { samples, rate: model.rate };
  }

  private getModel(): Promise<VoiceModel> {
    if (!this.model) {
      this.model = axios
        .get<VoiceModel>("speaking/model")
        .then(({ data }) => data);
      // the next one that asks may have more luck
      this.model.catch(() => {
        this.model = null;
      });
    }

    return this.model;
  }
}

export const voiceMaker = new VoiceMaker();

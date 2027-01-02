/** Gets words ready, so that the server can look for pictures that fit to them. */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import { WorkerCalls } from "@/lib/workerCalls";
import type { WordModel, WordsRequest } from "./words.worker";

/** The first answer may have to download the model, which is 54 MB. */
const PATIENCE = 300_000;
/** How long the model stays in memory. People often try other words. */
const KEEP_READY = 60_000;

const calls = new WorkerCalls<WordsRequest, string>({
  start: () =>
    new Worker(new URL("./words.worker.ts", import.meta.url), {
      type: "module",
    }),
  patience: PATIENCE,
  keepReady: KEEP_READY,
});

/**
 * Let the server know the numbers of a text, unless it does already.
 *
 * @throws An error if the model can't be downloaded, or this browser can't run it
 */
export async function prepareWords(text: string): Promise<void> {
  const { data: pieces, status } = await axios.post<ArrayBuffer>(
    "words/pieces",
    { text },
    { responseType: "arraybuffer" },
  );

  if (status === 204) {
    return;
  }

  const { data: model } = await axios.get<WordModel>("words/model");
  const numbers = await calls.ask(
    {
      model,
      baseUrl: new URL(`${baseUrl}browser_models/`, window.location.href).href,
      pieces,
    },
    [pieces],
  );
  await axios.post("words", { text, kind: model.kind, numbers });
}

/** Makes the voice on the CPU of the device that has the page open. */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import { fetchFile } from "@/lib/fetchFile";
import { answerQuestions } from "@/lib/workerCalls";
import { spellerOf, voiceOf } from "./models";
import type { SpeakRequest, SpeakResponse } from "./protocol";
import { readWords, Sounds } from "./sounds";
import { speak, type Say } from "./speak";

async function load({ model, baseUrl }: SpeakRequest) {
  const openModel = async (file: string) => {
    const [ort, content] = await Promise.all([
      import("onnxruntime-web/wasm") as Promise<typeof Ort>,
      fetchFile(baseUrl + file),
    ]);
    ort.env.logLevel = "error";
    ort.env.wasm.numThreads = 1;
    ort.env.wasm.wasmPaths = { wasm: runtime };
    return ort.InferenceSession.create(content, {
      executionProviders: ["wasm"],
      graphOptimizationLevel: "all",
      logSeverityLevel: 3,
    });
  };
  const [ort, session, words] = await Promise.all([
    import("onnxruntime-web/wasm") as Promise<typeof Ort>,
    openModel(model.voice),
    fetchFile(baseUrl + model.words),
  ]);
  // most sentences don't have words that need it
  let speller: Promise<Ort.InferenceSession> | null = null;
  const sounds = new Sounds(
    readWords(new TextDecoder().decode(words)),
    spellerOf(ort, () => (speller ??= openModel(model.speller)), model),
  );
  return { say: voiceOf(ort, session) as Say, sounds };
}

let loaded: { id: string; parts: ReturnType<typeof load> } | null = null;
const styles = new Map<string, Float32Array>();

answerQuestions(async (request: SpeakRequest): Promise<SpeakResponse> => {
  const { model, baseUrl, text, voice } = request;

  if (loaded?.id !== model.id) {
    loaded = { id: model.id, parts: load(request) };
    styles.clear();
    // the next one that asks may have more luck
    loaded.parts.catch(() => {
      loaded = null;
    });
  }

  const { file } =
    model.voices.find(({ name }) => name === voice) ?? model.voices[0];
  const [{ say, sounds }, style] = await Promise.all([
    loaded.parts,
    styles.get(file) ??
      fetchFile(baseUrl + file).then((content) => new Float32Array(content)),
  ]);
  styles.set(file, style);
  return { samples: await speak(say, sounds, model, style, text) };
});

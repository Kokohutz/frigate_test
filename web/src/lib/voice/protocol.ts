/** What the page and the worker that makes the voice say to each other. */

/** Made by docker/main/build_voice_model.py. */
export type VoiceModel = {
  id: string;
  /** The files, below the address of all models for browsers. */
  voice: string;
  speller: string;
  words: string;
  /** How many bytes a device has to get, once. */
  size: number;
  /** Samples per second. */
  rate: number;
  voices: VoiceKind[];
  /** The numbers of the signs for sounds that the voices know. */
  signs: Record<string, number>;
  /** What the speller knows. Its numbers are places in these. */
  letters: string;
  sounds: string;
};

export type VoiceKind = { name: string; kind: "woman" | "man"; file: string };

export type SpeakRequest = {
  model: VoiceModel;
  /** The address below which the files are. */
  baseUrl: string;
  text: string;
  voice: string;
};

export type SpeakResponse = {
  /** From -1 to 1, or null if there's nothing in the text that it can say. */
  samples: Float32Array<ArrayBuffer> | null;
};

/** What the page and the worker that recognizes sounds say to each other. */

/** Made by docker/main/build_sound_model.py. */
export type SoundModel = {
  /** Where the file is, below the address of all models for browsers. */
  file: string;
  id: string;
  /** Samples per second. */
  rate: number;
  /** How many kinds of sounds it knows. */
  classes: number;
};

/** Which of the model's classes belong to each sound. The likeliest one counts. */
export type SoundClasses = Record<string, number[]>;

/** From which likelihood on each sound counts. */
export type SoundLimits = Record<string, number>;

export type ListenRequest = {
  model: SoundModel;
  /** The address below which the files are. */
  baseUrl: string;
  /** From -1 to 1, as many per second as the model takes. */
  samples: Float32Array;
  classes: SoundClasses;
  limits: SoundLimits;
};

/** What can be heard, and when that is in seconds since the start. */
export type Heard = {
  /** dBFS of the loudest second. */
  loudness: number;
  sounds: Record<string, [likelihood: number, start: number, end: number]>;
};

export type ListenResponse = {
  heard: Heard;
  /** Milliseconds of work for the device. */
  runTime: number;
};

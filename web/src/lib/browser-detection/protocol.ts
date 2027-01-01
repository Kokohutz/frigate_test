/** What the page and its detection worker say to each other. */
import { AccessFailure } from "@/lib/gpu/adapter";
import { Box, Detection } from "./boxes";
import { Size } from "./sizes";

/** One of the models for GPUs. The size of its input can't be changed. */
export type GpuModelSize = {
  /** Where the file is, below the address of the models. */
  file: string;
  /** The same model for GPUs that can calculate with half precision. */
  half_file: string;
  width: number;
  height: number;
  /** How much there is to calculate for a picture, compared to the others. */
  work: number;
  /**
   * The answers to a known picture, which show whether a GPU is reliable, as
   * evenly spread samples of the sorted values of every output.
   */
  check: Record<string, { length: number; samples: number[] }>;
  /** How far off a reliable GPU may be, relative to how much the right ones vary. */
  max_deviation: number;
};

export type GpuModel = {
  /** Changes whenever the model does. */
  id: string;
  /** The strongest first. */
  sizes: GpuModelSize[];
  labels: Record<number, string>;
};

export type QuantizedTensor = {
  /** Where the model's file has the shape of this tensor. */
  shape_offset: number;
  /** A stored value stands for (value - zero) * scale. */
  scale: number;
  zero: number;
};

export type CpuModel = {
  id: string;
  file: string;
  input: QuantizedTensor;
  boxes: QuantizedTensor;
  scores: QuantizedTensor;
  /** Including the background, which is the first one. */
  classes: number;
  labels: Record<number, string>;
};

/** Made by docker/main/build_browser_models.py, the server adds the labels. */
export type BrowserModels = {
  gpu: GpuModel | null;
  cpu: CpuModel;
};

export type DetectionDevice = {
  kind: "gpu" | "cpu";
  /** Who made the GPU, in lower case, if the browser tells. */
  vendor: string | null;
  /** The GPU calculates with half precision, which is about twice as fast. */
  half: boolean;
  /** Up to how many pixels of a picture it looks at, null if that depends. */
  size: Size | null;
  /**
   * How far its answers to a known picture were off, relative to how much the right
   * ones vary. Null if there was no such test.
   */
  deviation: number | null;
};

export type LoadRequest = {
  type: "load";
  /** The address that the models' files are relative to. */
  baseUrl: string;
} & (
  | {
      device: "gpu";
      model: GpuModelSize;
      labels: Record<number, string>;
      /** Also use a GPU that is only simulated by the CPU, for tests. */
      allowSoftwareGpu: boolean;
    }
  | { device: "cpu"; model: CpuModel }
);

export type DetectRequest = {
  type: "detect";
  id: number;
  /** A JPEG or a frame, which is closed after use. */
  picture: VideoFrame | ImageBitmap | Blob;
  /**
   * The part of the picture to look at, all of it by default, or null to leave it at
   * the close-ups.
   */
  area?: Box | null;
  /** Parts to look at as well, and more closely. */
  closeUps?: Box[];
  minScore: number;
  /**
   * How many milliseconds it may take, null if there's time for a thorough look.
   * CPUs look at less detail to keep it.
   */
  budget: number | null;
  /** Whether to make a tiny copy of the picture as well. */
  wantsCopy?: boolean;
};

export type WorkerRequest = LoadRequest | DetectRequest;

/** Why a device can't be used. */
export type LoadFailure =
  | AccessFailure
  /** The model could not be downloaded or started. */
  | "load"
  /** The device calculates wrong results. */
  | "wrong";

export type WorkerResponse =
  | { type: "loaded"; device: DetectionDevice }
  | { type: "load-failed"; failure: LoadFailure; message: string }
  | {
      type: "detected";
      id: number;
      /** With boxes in the part of the picture that was looked at, if there was one. */
      detections: Detection[];
      /** The same for each of the parts, with boxes in them. */
      closeUps: Detection[][];
      /** Milliseconds of work for the device, for everything together. */
      runTime: number;
      /** How bright each part of the picture is, if that was asked for. */
      copy?: Uint8Array;
    }
  | { type: "detect-failed"; id: number; message: string }
  /** The GPU is gone, for example because its driver was restarted. */
  | { type: "lost"; message: string };
